"""
Telegram yordamchilari: rasm + matn yuborish, signal kuzatuvi (pump/dump).

MUAMMO: Telegram rasm izohi (caption) 1024 belgigacha. Uzun matn yuborilmay qolardi.
YECHIM: matn sig'sa — rasm izohida, sig'masa — rasm alohida, matn keyingi xabarda.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Iterable, Optional

logger = logging.getLogger("nozik.tg")

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096

RESULT_TEXT = {
    "tp3": "🏆 TP3 достигнут (сильный импульс)",
    "run": "🚀 TP3 взят, остаток закрыт по трейлингу",
    "trail": "✅ TP1 взят, остаток закрыт по трейлингу (в плюс)",
    "lock": "✅✅ TP1+TP2 взяты, остаток закрыт по TP1",
    "tp2": "✅✅ TP2 достигнут",
    "be": "✅ TP1 взят, остаток закрыт в безубытке",
    "be0": "➖ Цена дошла до порога безубытка и вернулась — закрыто в 0R",
    "sl": "❌ Сработал SL",
    "expired": "⏱ Срок сигнала истёк (позиция закрыта по рынку)",
    "stale": "⏸ Импульс затух — закрыто досрочно по рынку",
}



# ----------------------------------------------------------------------
# Yuborilgan xabarlar jurnali va avto-tozalash
# ----------------------------------------------------------------------
_MSGS_READY = False
_PATCHED = False
HARD_TTL_SEC = 44 * 3600   # Telegram 48 soatdan eski xabarni o'chirtirmaydi — shundan oldin majburan o'chiramiz


def _ensure_msgs() -> None:
    global _MSGS_READY
    if _MSGS_READY:
        return
    from engine import db
    with db.tx() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS bot_msgs ("
                     "chat_id BIGINT NOT NULL, message_id BIGINT NOT NULL, sent_ts BIGINT NOT NULL, "
                     "symbol TEXT, tf TEXT, sig_ts BIGINT)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_botmsgs_ts ON bot_msgs (sent_ts)")
    _MSGS_READY = True


def log_msg(chat_id, message_id, sig=None) -> None:
    """Xabarni jurnalga yozadi. sig=(symbol, tf, sent_ts) — signalga tegishli bo'lsa."""
    try:
        _ensure_msgs()
        from engine import db
        sym, tf, sts = (sig if sig and sig[2] else (None, None, None))
        with db.tx() as conn:
            conn.execute("INSERT INTO bot_msgs (chat_id, message_id, sent_ts, symbol, tf, sig_ts) VALUES (?,?,?,?,?,?)",
                         (int(chat_id), int(message_id), int(time.time()), sym, tf, int(sts) if sts else None))
    except Exception as e:
        logger.warning(f"Xabarni jurnalga yozib bo'lmadi: {e}")


def _expired_rows(limit: int = 500) -> list:
    import config as C
    from engine import db
    _ensure_msgs()
    now = int(time.time())
    ttl = max(1, int(C.MSG_TTL_HOURS)) * 3600
    with db.tx() as conn:
        rows = conn.execute(
            "SELECT b.chat_id, b.message_id FROM bot_msgs b "
            "LEFT JOIN signals s ON s.symbol=b.symbol AND s.tf=b.tf AND s.sent_ts=b.sig_ts "
            "WHERE (b.sig_ts IS NULL AND b.sent_ts < ?) "
            "   OR (b.sig_ts IS NOT NULL AND s.id IS NULL AND b.sent_ts < ?) "
            "   OR (s.closed_ts IS NOT NULL AND s.closed_ts < ?) "
            "   OR b.sent_ts < ? LIMIT ?",
            (now - ttl, now - ttl, now - ttl, now - HARD_TTL_SEC, int(limit))).fetchall()
    return [(int(c), int(m)) for c, m in rows]


def _forget(rows: list) -> None:
    from engine import db
    with db.tx() as conn:
        for c, m in rows:
            conn.execute("DELETE FROM bot_msgs WHERE chat_id=? AND message_id=?", (c, m))


async def delete_ids(bot, chat_id: int, ids: list) -> None:
    """Xabarlarni 100 tadan o'chiradi (topilmaganlari e'tiborsiz qoldiriladi)."""
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=chunk)
        except Exception as e:
            logger.warning(f"delete_messages xato ({chat_id}): {e} — birma-bir urinaman")
            for mid in chunk:
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=mid)
                except Exception:
                    pass
        await asyncio.sleep(0.2)


async def cleanup(bot) -> int:
    """Muddati o'tgan xabarlarni chatdan o'chiradi va jurnaldan olib tashlaydi."""
    total = 0
    while True:
        rows = await asyncio.to_thread(_expired_rows)
        if not rows:
            break
        by_chat: dict = {}
        for c, m in rows:
            by_chat.setdefault(c, []).append(m)
        for c, ids in by_chat.items():
            await delete_ids(bot, c, ids)
        await asyncio.to_thread(_forget, rows)   # o'chmaganlari ham (allaqachon yo'q / juda eski) jurnaldan chiqadi
        total += len(rows)
        if len(rows) < 500:
            break
    if total:
        logger.info(f"Chat tozalandi: {total} ta xabar o'chirildi")
    return total


def install_reply_logging() -> None:
    """Botning buyruqqa javoblari (reply_text) ham jurnalga tushsin."""
    global _PATCHED
    if _PATCHED:
        return
    from telegram import Message
    orig = Message.reply_text

    async def reply_text(self, *a, **k):
        m = await orig(self, *a, **k)
        try:
            await asyncio.to_thread(log_msg, m.chat_id, m.message_id)
        except Exception:
            pass
        return m

    Message.reply_text = reply_text
    _PATCHED = True


def p(x: float) -> str:
    """Narx matni. Juda kichik narxlar (PEPE...) ilmiy yozuvsiz: 0.0000123."""
    if x and abs(x) < 1e-4:
        import math
        dec = int(-math.floor(math.log10(abs(x)))) + 3
        return f"{x:.{dec}f}"
    return f"{x:.6g}"


def live_markup(symbol: str, sent_ts: Optional[int]):
    """Rasm ostidagi "📊 Jonli grafik" tugmasi (Telegram Mini App). Sozlanmagan bo'lsa — None."""
    import config as C
    if not (C.USE_WEBAPP and sent_ts and symbol):
        return None
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    url = f"{C.WEBAPP_URL}/app?s={symbol}&t={int(sent_ts)}"
    return InlineKeyboardMarkup([[InlineKeyboardButton("📊 Живой график", web_app=WebAppInfo(url=url))]])


async def send_with_chart(bot, chat_id, text: str, buf, parse_mode=None, reply_markup=None, sig=None):
    """Admin chat'ga rasm + matn. Matn sig'masa — alohida xabar. reply_markup — tugma (rasm/matn ostida).
    Tugma xato bersa (masalan guruh chat) — xabar tugmasiz qayta yuboriladi, signal yo'qolmaydi."""
    try:
        return await _send(bot, chat_id, text, buf, parse_mode, reply_markup, sig)
    except Exception as e:
        if reply_markup is None:
            raise
        logger.warning(f"Tugma bilan yuborib bo'lmadi ({chat_id}): {e} — tugmasiz qayta urinaman")
        return await _send(bot, chat_id, text, buf, parse_mode, None, sig)


async def _send(bot, chat_id, text: str, buf, parse_mode, reply_markup, sig=None):
    """Yuborilgan OXIRGI xabarni qaytaradi (signal matni/tugmasi shu xabarda)."""
    if buf is not None:
        buf.seek(0)
        if len(text) <= CAPTION_LIMIT:
            m = await bot.send_photo(chat_id=chat_id, photo=buf, caption=text, parse_mode=parse_mode,
                                     reply_markup=reply_markup)
            await asyncio.to_thread(log_msg, chat_id, m.message_id, sig)
            return m
        m0 = await bot.send_photo(chat_id=chat_id, photo=buf)
        await asyncio.to_thread(log_msg, chat_id, m0.message_id, sig)
    m = await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode,
                               reply_markup=reply_markup)
    await asyncio.to_thread(log_msg, chat_id, m.message_id, sig)
    return m


async def _track(bot, chat_id, msg, track) -> None:
    """Signal xabari id sini saqlaydi (keyingi TP/SL xabarlari shunga reply bo'ladi); ixtiyoriy zakrepit."""
    import config as C
    from engine import evaluator
    symbol, tf, sent_ts = track
    await asyncio.to_thread(evaluator.save_msg, symbol, tf, sent_ts, chat_id, msg.message_id)
    if C.PIN_ACTIVE_SIGNALS:
        try:
            await bot.pin_chat_message(chat_id=chat_id, message_id=msg.message_id,
                                       disable_notification=True)
        except Exception as e:
            logger.warning(f"Signalni zakrepit qilib bo'lmadi ({chat_id}): {e}")


async def broadcast(bot, chat_ids: Iterable[int], text: str, buf=None, parse_mode=None,
                    reply_markup=None, track=None) -> int:
    """track=(symbol, tf, sent_ts) berilsa — xabar id si saqlanadi va notify() shunga reply qiladi.
    Qaytaradi: muvaffaqiyatli yuborilgan chatlar soni (0 = hech kimga yetmadi)."""
    ok = 0
    for chat_id in chat_ids:
        try:
            msg = await send_with_chart(bot, chat_id, text, buf, parse_mode, reply_markup, sig=track)
        except Exception as e:
            logger.error(f"Xabar yuborishda xato ({chat_id}): {e}")
            continue
        ok += 1
        if track and track[2] and msg is not None:
            try:
                await _track(bot, chat_id, msg, track)
            except Exception as e:
                logger.warning(f"Signal xabarini kuzatishda xato ({chat_id}): {e}")
    return ok


async def notify(bot, chat_ids: Iterable[int], text: str, symbol: str, tf: str, sent_ts,
                 parse_mode=None, unpin: bool = False) -> None:
    """Signal bo'yicha yangilik (TP1/TP2/SL/muddat...) — ASL signal xabariga REPLY qilib yuboradi.
    Asl xabar topilmasa yoki o'chirilgan bo'lsa — oddiy xabar sifatida boradi."""
    import config as C
    from engine import evaluator
    ids = {}
    if C.REPLY_TO_SIGNAL and sent_ts:
        for chat, mid in await asyncio.to_thread(evaluator.get_msgs, symbol, tf, sent_ts):
            ids[chat] = mid
    for chat_id in chat_ids:
        mid = ids.get(chat_id)
        try:
            if mid:
                m = await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode,
                                           reply_to_message_id=mid, allow_sending_without_reply=True)
            else:
                m = await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode)
            await asyncio.to_thread(log_msg, chat_id, m.message_id, (symbol, tf, sent_ts))
        except Exception as e:
            logger.error(f"Yangilik yuborishda xato ({chat_id}): {e}")
        if unpin and mid and C.PIN_ACTIVE_SIGNALS:
            try:
                await bot.unpin_chat_message(chat_id=chat_id, message_id=mid)
            except Exception as e:
                logger.warning(f"Zakrepni olib bo'lmadi ({chat_id}): {e}")


def progress_text(ev: dict, label: str) -> str:
    """TP1/TP2 olinganda: pozitsiyani qo'lda boshqarish uchun qisqa ko'rsatma."""
    import config as C
    sym, side, st, three = ev["symbol"], ev["side"], ev["stage"], ev["three"]
    tr = (f"; дальше тянем SL за ценой (~{C.PUMP_TRAIL_EARLY_R:g}R от пика)" if C.PUMP_TRAIL_EARLY_R > 0 else "")
    if st == 1:
        part = "40%" if three else "50%"
        return f"🎯 TP1 · {sym} {side}\nЗакройте ~{part}, SL → вход ({ev['entry']:.6g}){tr}"
    if not three:
        return f"🎯🎯 TP2 · {sym} {side}\nПозиция закрыта полностью"
    if st >= 3:
        import config as C
        return (f"🏆 TP3 · {sym} {side}\nОстаток ~30% НЕ закрываем: SL → TP2 ({ev['tp2']:.6g}), "
                f"дальше тянем за ценой (~{C.PUMP_RUN_TRAIL_R:g}R от пика). Новые SL придут ответом")
    return (f"🎯🎯 TP2 · {sym} {side}\nЗакройте ~30%, SL → TP1 ({ev['tp1']:.6g}), "
            f"остаток к TP3 ({ev['tp3']:.6g}){tr}")


def result_text(r: dict, label: str) -> str:
    """Signal yopilganda yakuniy xabar (qisqa)."""
    extra = ""
    if r.get("mfe_r") is not None:
        extra = f" · MFE {r['mfe_r']:.1f}R / MAE {r['mae_r']:.1f}R"
    return (f"{RESULT_TEXT.get(r['status'], r['status'])}\n"
            f"{r['symbol']} {r['side']}: {r['result_r']:+.2f}R{extra}")
