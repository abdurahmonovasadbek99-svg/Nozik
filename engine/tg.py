"""
Telegram yordamchilari: rasm + matn yuborish, signal kuzatuvi (pump/dump).

MUAMMO: Telegram rasm izohi (caption) 1024 belgigacha. Uzun matn yuborilmay qolardi.
YECHIM: matn sig'sa — rasm izohida, sig'masa — rasm alohida, matn keyingi xabarda.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Iterable, Optional

logger = logging.getLogger("nozik.tg")

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096

RESULT_TEXT = {
    "tp3": "🏆 TP3 достигнут (сильный импульс)",
    "lock": "✅✅ TP1+TP2 взяты, остаток закрыт по TP1",
    "tp2": "✅✅ TP2 достигнут",
    "be": "✅ TP1 взят, остаток закрыт в безубытке",
    "be0": "➖ Цена дошла до +0.5R и вернулась — закрыто в безубытке",
    "sl": "❌ Сработал SL",
    "expired": "⏱ Срок сигнала истёк (позиция закрыта по рынку)",
    "stale": "⏸ Импульс затух — закрыто досрочно по рынку",
}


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


async def send_with_chart(bot, chat_id, text: str, buf, parse_mode=None, reply_markup=None):
    """Admin chat'ga rasm + matn. Matn sig'masa — alohida xabar. reply_markup — tugma (rasm/matn ostida).
    Tugma xato bersa (masalan guruh chat) — xabar tugmasiz qayta yuboriladi, signal yo'qolmaydi."""
    try:
        return await _send(bot, chat_id, text, buf, parse_mode, reply_markup)
    except Exception as e:
        if reply_markup is None:
            raise
        logger.warning(f"Tugma bilan yuborib bo'lmadi ({chat_id}): {e} — tugmasiz qayta urinaman")
        return await _send(bot, chat_id, text, buf, parse_mode, None)


async def _send(bot, chat_id, text: str, buf, parse_mode, reply_markup):
    """Yuborilgan OXIRGI xabarni qaytaradi (signal matni/tugmasi shu xabarda)."""
    if buf is not None:
        buf.seek(0)
        if len(text) <= CAPTION_LIMIT:
            return await bot.send_photo(chat_id=chat_id, photo=buf, caption=text, parse_mode=parse_mode,
                                        reply_markup=reply_markup)
        await bot.send_photo(chat_id=chat_id, photo=buf)
    return await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode,
                                  reply_markup=reply_markup)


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
            msg = await send_with_chart(bot, chat_id, text, buf, parse_mode, reply_markup)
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
                await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode,
                                       reply_to_message_id=mid, allow_sending_without_reply=True)
            else:
                await bot.send_message(chat_id=chat_id, text=text[:MESSAGE_LIMIT], parse_mode=parse_mode)
        except Exception as e:
            logger.error(f"Yangilik yuborishda xato ({chat_id}): {e}")
        if unpin and mid and C.PIN_ACTIVE_SIGNALS:
            try:
                await bot.unpin_chat_message(chat_id=chat_id, message_id=mid)
            except Exception as e:
                logger.warning(f"Zakrepni olib bo'lmadi ({chat_id}): {e}")


def progress_text(ev: dict, label: str) -> str:
    """TP1/TP2 olinganda: pozitsiyani qo'lda boshqarish uchun qisqa ko'rsatma."""
    sym, side, st, three = ev["symbol"], ev["side"], ev["stage"], ev["three"]
    if st == 1:
        part = "40%" if three else "50%"
        return f"🎯 TP1 · {sym} {side}\nЗакройте ~{part}, SL → вход ({ev['entry']:.6g})"
    if not three:
        return f"🎯🎯 TP2 · {sym} {side}\nПозиция закрыта полностью"
    return (f"🎯🎯 TP2 · {sym} {side}\nЗакройте ~30%, SL → TP1 ({ev['tp1']:.6g}), "
            f"остаток к TP3 ({ev['tp3']:.6g})")


def result_text(r: dict, label: str) -> str:
    """Signal yopilganda yakuniy xabar (qisqa)."""
    extra = ""
    if r.get("mfe_r") is not None:
        extra = f" · MFE {r['mfe_r']:.1f}R / MAE {r['mae_r']:.1f}R"
    return (f"{RESULT_TEXT.get(r['status'], r['status'])}\n"
            f"{r['symbol']} {r['side']}: {r['result_r']:+.2f}R{extra}")
