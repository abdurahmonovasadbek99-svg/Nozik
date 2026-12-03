"""
Nozik Bot v8 (Pump/Dump) - Asosiy Telegram interfeysi.
Signal mantig'i signals/pump_detector.py da, bu fayl faqat Telegram bilan muloqot qatlami.
"""
import asyncio
import datetime
import logging
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

from telegram import Update, ReplyKeyboardMarkup, BotCommand
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

import config as C
from config import (
    TELEGRAM_BOT_TOKEN,
    ADMIN_CHAT_IDS,
    DAILY_REPORT_HOUR_UTC,
    WEEKLY_REPORT_WEEKDAY,
    SELF_PING_INTERVAL_SECONDS,
    PORT,
)
from engine import db, tg, runtime_settings
from engine.evaluator import init_db, get_stats_since
from engine import features, xex
from keepalive import start_self_ping
from signals import pump_detector

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)  # token URL'da chiqmasin
logger = logging.getLogger("nozik")

MAIN_MENU = ReplyKeyboardMarkup(
    [
        ["🔍 Сканирование", "📈 Статистика"],
        ["📊 Отчёт", "⚙️ Настройки"],
    ],
    resize_keyboard=True,
)


def _is_admin(update: Update) -> bool:
    """Buyruqlar faqat ADMIN_CHAT_IDS ro'yxatidagi foydalanuvchilar uchun."""
    user = update.effective_user
    return user is not None and user.id in ADMIN_CHAT_IDS


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        uid = update.effective_user.id if update.effective_user else "?"
        await update.message.reply_text(
            "Этот бот приватный — доступ закрыт.\n"
            f"Ваш Telegram ID: {uid}\n"
            "Отправьте этот ID владельцу бота, чтобы он добавил вас."
        )
        return
    await update.message.reply_text(
        "🤖 <b>Nozik</b> · v8.1\n"
        "Pump/Dump детектор\n\n"
        "🔍 /pd_scan — проверить рынок\n"
        "🎯 /pd_check SYMBOL — разбор монеты\n"
        "📊 /report · /pd_stats — статистика\n"
        "🎚 /pd_mode — режим: sensitive / balanced / strict\n"
        "⚙️ /params — параметры кнопками\n\n"
        "Сигнал приходит с графиком; подсказки по SL/TP и итог — ответом на него (сигнал закреплён).",
        reply_markup=MAIN_MENU, parse_mode="HTML",
    )


async def cmd_myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Доступна ВСЕМ: показывает Telegram ID, чтобы владелец мог добавить человека."""
    user = update.effective_user
    if user is None:
        return
    await update.message.reply_text(
        f"Ваш Telegram ID: {user.id}\n"
        "Отправьте его владельцу бота, чтобы получать сигналы."
    )


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        return
    text = (
        "⚙️ <b>Настройки</b>\n\n"
        f"⏱ Скорость: pump-скан {pump_detector.STATE.get('last_dur', '—')} с · потоков {C.PUMP_WORKERS}\n"
        f"🛡 BTC-фильтр: {'да' if C.USE_BTC_FILTER else 'нет'}\n"
        f"🌐 Биржи: {xex.status_line()} · крупные монеты: {'да' if C.INCLUDE_MAJORS else 'нет'}\n"
        f"💸 Издержки: {C.FEE_PCT}% + {C.SLIPPAGE_PCT}% за сторону\n\n"
        + pump_detector.settings_text() + "\n"
        f"🗄 {db.BACKEND} · доступ: {len(ADMIN_CHAT_IDS)}\n"
        "Изменить: /params или /set ИМЯ ЗНАЧЕНИЕ"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_xex(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/xex — boshqa birjalar ishlayaptimi; /xex SYMBOL — shu coin barcha birjalarda."""
    if not _is_admin(update):
        return
    sym = context.args[0].upper() if context.args else None
    if sym and not sym.endswith("USDT"):
        sym += "USDT"
    try:
        text = await asyncio.to_thread(xex.report, sym)
    except Exception as e:
        logger.error(f"/xex xatosi: {e}")
        text = "❌ Не удалось получить данные бирж. Смотрите логи."
    await update.message.reply_text(text)


async def handle_menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        return
    if await runtime_settings.handle_text(update, context):
        return
    text = update.message.text

    if text == "🔍 Сканирование":
        await pump_detector.cmd_pd_scan(update, context)
    elif text == "📈 Статистика":
        await pump_detector.cmd_pd_stats(update, context)
    elif text == "📊 Отчёт":
        await cmd_report(update, context)
    elif text == "⚙️ Настройки":
        await cmd_settings(update, context)
    else:
        await update.message.reply_text(
            "Не понял. Выберите пункт в меню внизу или введите команду, например /pd_check SYMBOL."
        )


def _format_period_report(title: str, seconds: int) -> str:
    st = get_stats_since(seconds, pump_detector.TF)
    lines = [f"{title}\n", f"🚀 Pump/Dump: отправлено сигналов {st['total_sent']}"]
    if st["total_closed"] > 0:
        pf = f" | PF {st['profit_factor']}" if st["profit_factor"] is not None else ""
        lines.append(f"Закрыто: {st['total_closed']} (после издержек)")
        lines.append(f"Прибыльных: {st['wins']} ({st['winrate_pct']}%)")
        lines.append(f"Итого: {st['total_r']:+.2f}R{pf}")
        lines.append(f"Среднее: {st['avg_r']:+.2f}R")
        if st["best"]:
            lines.append(f"Лучший: {st['best'][0]} ({st['best'][1]:+.2f}R)")
        if st["worst"]:
            lines.append(f"Худший: {st['worst'][0]} ({st['worst'][1]:+.2f}R)")
    else:
        lines.append("Закрытых сигналов пока нет.")
    return "\n".join(lines)


async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        return
    text = await asyncio.to_thread(
        lambda: _format_period_report("📅 Последние 24 часа", 86400)
        + "\n\n" + _format_period_report("🗓 Последние 7 дней", 604800))
    await update.message.reply_text(text)


async def scheduled_daily_report(context: ContextTypes.DEFAULT_TYPE):
    text = await asyncio.to_thread(_format_period_report, "📅 Дневной отчёт", 86400)
    await tg.broadcast(context.bot, ADMIN_CHAT_IDS, text)


async def scheduled_weekly_report(context: ContextTypes.DEFAULT_TYPE):
    text = await asyncio.to_thread(_format_period_report, "🗓 Недельный отчёт", 604800)
    await tg.broadcast(context.bot, ADMIN_CHAT_IDS, text)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def do_HEAD(self):  # UptimeRobot HEAD so'rovi yuborishi mumkin
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        pass


def run_health_server():
    """Health-check + Telegram Mini App (jonli grafik) — BIR portda (webapp/server.py)."""
    from webapp.server import run_server
    run_server(PORT)


async def _post_init(app: Application):
    try:                                       # v7.2: boshqa birjalar tickerlari (fon oqimi, skanerni kutdirmaydi)
        xex.start_background()
    except Exception as e:
        logger.error(f"xex fon oqimi ishga tushmadi: {e}")
    if C.USE_LIQ_STREAM:                       # v6.9: likvidatsiya oqimi (fon vazifa)
        try:
            from engine import liq
            task = asyncio.create_task(liq.run())

            def _liq_done(t):
                if not t.cancelled() and t.exception():
                    logger.error(f"Likvidatsiya oqimi to'xtadi: {t.exception()}")
            task.add_done_callback(_liq_done)
            app.bot_data["liq_task"] = task
        except Exception as e:                  # bot baribir ishga tushsin
            logger.error(f"Likvidatsiya oqimi ishga tushmadi: {e}")
    await app.bot.set_my_commands([
        BotCommand("pd_scan", "Скан Pump/Dump"),
        BotCommand("pd_check", "Разбор одной монеты"),
        BotCommand("pd_why", "Почему нет сигнала по монете"),
        BotCommand("pd_mode", "Режим: sensitive / balanced / strict"),
        BotCommand("pd_backtest", "Бэктест Pump/Dump"),
        BotCommand("report", "Отчёт 24ч / 7 дней"),
        BotCommand("pd_stats", "Статистика Pump/Dump"),
        BotCommand("features", "Что реально работает (по сделкам)"),
        BotCommand("params", "Параметры кнопками"),
        BotCommand("settings", "Текущие настройки"),
    ])


CARD_VERSION = "v7.0-RU"


def main():
    logger.info("Карточка сигнала: %s (русский интерфейс)", CARD_VERSION)
    if not TELEGRAM_BOT_TOKEN:
        raise SystemExit(
            "XATO: TELEGRAM_BOT_TOKEN topilmadi! "
            "Render'da Environment Variables bo'limini tekshiring."
        )

    init_db()
    runtime_settings.init()   # v6.7: Telegram'dan saqlangan parametrlarni qo'llash (job'lardan OLDIN)
    if db.BACKEND != "postgres" and os.environ.get("RENDER"):
        logger.warning("SQLite + Render: statistika va cooldown har deploy'da o'chadi. "
                       "DATABASE_URL (PostgreSQL) o'rnating.")

    threading.Thread(target=run_health_server, daemon=True).start()

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).post_init(_post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", cmd_myid))
    app.add_handler(CommandHandler("report", cmd_report))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(CommandHandler("xex", cmd_xex))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_menu_text))

    runtime_settings.register(app)  # /params, /set, /reset_param
    features.register(app)          # v7.0: /features
    pump_detector.register(app)  # pump/dump detektori (o'z job'lari bilan)

    start_self_ping()
    app.job_queue.run_daily(
        scheduled_daily_report,
        time=datetime.time(hour=DAILY_REPORT_HOUR_UTC, minute=0),
    )
    app.job_queue.run_daily(
        scheduled_weekly_report,
        time=datetime.time(hour=DAILY_REPORT_HOUR_UTC, minute=0),
        days=(WEEKLY_REPORT_WEEKDAY,),
    )

    logger.info("Nozik Bot v8 (Pump/Dump) ishga tushdi.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
