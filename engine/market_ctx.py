"""
engine/market_ctx.py  (v6.9)
Pump/Dump signali uchun bozor konteksti. Hammasi Bybit REST, faqat YAKUNIY signal oldidan
(skanerlash paytida emas) chaqiriladi — so'rovlar soni juda kam:

  * taker_share   — oxirgi ~5 daqiqadagi haqiqiy taker sotib olish ulushi (recent-trade, 1 so'rov)
  * long_share    — Long/Short account ratio (account-ratio, 1 so'rov)
  * pump_ctx      — pump/dump uchun yuqoridagilar + likvidatsiyalar (engine.liq, xotiradan)

Har bir qiymat olinmasa None: filtr jimgina o'tkazib yuboriladi, signal to'xtamaydi.
Sinxron funksiyalar — async koddan asyncio.to_thread bilan chaqiring.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import config as C
from engine import bybit as A

logger = logging.getLogger("nozik.ctx")


def _f(x) -> Optional[float]:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def taker_share(sym: str, window_sec: int = 300, min_trades: int = 20) -> Optional[float]:
    """Taker SOTIB OLISH ulushi (0..1), notional bo'yicha. Yetarli savdo bo'lmasa None."""
    d = A._get("https://api.bybit.com/v5/market/recent-trade",
               {"category": "linear", "symbol": sym, "limit": 1000})
    time.sleep(0.02)
    try:
        if not d or d.get("retCode") != 0:
            return None
        cut = (time.time() - window_sec) * 1000
        buy = sell = 0.0
        n = 0
        for t in d["result"]["list"]:
            if float(t["time"]) < cut:
                continue
            usd = float(t["price"]) * float(t["size"])
            n += 1
            if t["side"] == "Buy":
                buy += usd
            else:
                sell += usd
        if n < min_trades or buy + sell <= 0:
            return None
        return buy / (buy + sell)
    except Exception:
        return None


def long_share(sym: str) -> Optional[float]:
    """Long/Short account ratio: LONG akkauntlar ulushi (0..1). Olinmasa None."""
    d = A._get("https://api.bybit.com/v5/market/account-ratio",
               {"category": "linear", "symbol": sym, "period": "5min", "limit": 1})
    time.sleep(0.1)
    try:
        if not d or d.get("retCode") != 0:
            return None
        row = d["result"]["list"][0]
        v = _f(row.get("buyRatio"))
        return v if v is not None and 0 <= v <= 1 else None
    except Exception:
        return None


def pump_ctx(sym: str, up: bool) -> dict:
    """Pump/dump uchun kontekst, HARAKAT TOMONIGA nisbatan:
    taker (harakat tomonidagi taker ulushi), crowd (harakat tomonidagi akkaunt ulushi),
    liq_with / liq_against (USD)."""
    ctx: dict = {"taker": None, "crowd": None, "liq_with": 0.0, "liq_against": 0.0, "liq_ok": False}
    if C.PUMP_USE_CTX:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:           # v7.0: ikkalasi bir vaqtda
            ft, fl = ex.submit(taker_share, sym), ex.submit(long_share, sym)
            t, ls = ft.result(), fl.result()
        if t is not None:
            ctx["taker"] = t if up else 1 - t
        if ls is not None:
            ctx["crowd"] = ls if up else 1 - ls
    if C.PUMP_USE_LIQ:
        from engine import liq
        s = liq.summary(sym, up)
        if s is not None:
            ctx["liq_with"], ctx["liq_against"] = s
            ctx["liq_ok"] = True
    return ctx
