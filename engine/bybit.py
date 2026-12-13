"""
engine/bybit.py
Bybit (USDT perpetual) uchun umumiy HTTP va klayn yordamchilari.
Pump/Dump detektori, market_ctx, volatility va webapp shu moduldan foydalanadi.
Barcha funksiyalar sinxron. Async koddan: await asyncio.to_thread(...)
"""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional, Tuple

import requests

import config as C

logger = logging.getLogger("nozik.bybit")

# candle = (ts_ms, open, high, low, close, volume)
Candle = Tuple[int, float, float, float, float, float]

_MAJOR_LIST = {
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT", "TONUSDT", "LTCUSDT",
    "DOTUSDT", "BCHUSDT", "SUIUSDT", "XAUTUSDT", "PAXGUSDT",
}


# TradFi (aksiya / ETF / indeks / metall) perpetual'lari: kripto pump/dump emas, yupqa likvidlik va
# AQSh bozor soatlariga bog'liq. Ro'yxat config.py: TRADFI_EXTRA orqali kengaytiriladi.
_TRADFI_BASES = {
    "NVDL", "NVDA", "NVDS", "TSLA", "TSLL", "TSLS", "AAPL", "MSFT", "GOOGL", "GOOG", "AMZN", "NFLX",
    "AMD", "INTC", "PLTR", "SPY", "QQQ", "IWM", "DIA", "TQQQ", "SQQQ", "SOXL", "SOXS", "SPXL", "SPXS",
    "TLT", "GLD", "SLV", "USO", "UNG", "XAU", "XAG", "XPT", "XPD", "XCU", "WTI", "BRENT", "NATGAS",
}


def is_tradfi(sym: str) -> bool:
    base = sym[:-4] if sym.endswith("USDT") else sym
    extra = {str(x).upper() for x in getattr(C, "TRADFI_EXTRA", [])}
    return base.upper() in _TRADFI_BASES or base.upper() in extra


def excluded(sym: str) -> bool:
    """EXCLUDE_SYMBOLS har doim chiqariladi; TradFi (EXCLUDE_TRADFI=True bo'lsa) chiqariladi;
    yirik coinlar INCLUDE_MAJORS=0 bo'lsa chiqariladi. Qiymatlar jonli o'qiladi (config.py)."""
    if sym in C.EXCLUDE_SYMBOLS:
        return True
    if getattr(C, "EXCLUDE_TRADFI", True) and is_tradfi(sym):
        return True
    return (not C.INCLUDE_MAJORS) and sym in _MAJOR_LIST


_S = requests.Session()
_adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=24)
_S.mount("https://", _adapter)
_S.mount("http://", _adapter)

_WARNED: Dict[str, float] = {}


def _warn_once(key: str, msg: str, every: int = 900):
    """Bir xil ogohlantirishni har 15 daqiqada ko'pi bilan bir marta yozadi."""
    now = time.time()
    if now - _WARNED.get(key, 0) > every:
        _WARNED[key] = now
        logger.warning(msg)


def _get(url: str, params: dict, timeout: int = 10, retries: int = 2):
    """GET + JSON. 429/5xx va tarmoq xatolarida qisqa kutib qayta urinadi."""
    host = url.split("/")[2]
    for attempt in range(retries + 1):
        try:
            r = _S.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            if r.status_code not in (418, 429, 500, 502, 503, 504):
                # 403/451 — region bloki: qayta urinib bo'lmaydi, lekin LOGDA ko'rinsin
                _warn_once(f"{host}:{r.status_code}",
                           f"{host} HTTP {r.status_code} qaytardi (region bloki bo'lishi mumkin — "
                           "Render region'ini Singapore/Frankfurt qiling)")
                return None
        except Exception as e:
            _warn_once(f"{host}:exc", f"{host} so'rovi xato: {e}")
        if attempt < retries:
            time.sleep(0.6 * (attempt + 1))
    return None


def _row(r) -> Candle:
    return (int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))


def bybit_klines(symbol: str, interval: str, limit: int = 200) -> Optional[List[Candle]]:
    d = _get("https://api.bybit.com/v5/market/kline",
             {"category": "linear", "symbol": symbol, "interval": interval, "limit": limit})
    if not d or d.get("retCode") != 0:
        return None
    return [_row(r) for r in reversed(d["result"]["list"])]


def bybit_klines_history(symbol: str, interval: str, bars: int,
                         sleep: float = 0.12) -> List[Candle]:
    """Bybit tarixini sahifalab oladi (har so'rov <=1000 sham). Eskidan yangiga."""
    out: Dict[int, Candle] = {}
    end = None
    while len(out) < bars:
        params = {"category": "linear", "symbol": symbol, "interval": interval, "limit": 1000}
        if end:
            params["end"] = end
        d = _get("https://api.bybit.com/v5/market/kline", params)
        if not d or d.get("retCode") != 0:
            break
        rows = d["result"]["list"]
        if not rows:
            break
        for r in rows:
            out[int(r[0])] = _row(r)
        if len(rows) < 1000:
            break
        end = min(int(r[0]) for r in rows) - 1
        time.sleep(sleep)
    res = [out[t] for t in sorted(out)]
    return res[-bars:]


def universe(min_turnover: Optional[float] = None, max_turnover: Optional[float] = None) -> List[str]:
    """Bybit USDT futures ro'yxati (oborot bo'yicha kamayish tartibida). /pd_backtest uchun."""
    lo = C.PUMP_MIN_TURNOVER_USDT if min_turnover is None else min_turnover
    hi = C.PUMP_MAX_TURNOVER_USDT if max_turnover is None else max_turnover
    d = _get("https://api.bybit.com/v5/market/tickers", {"category": "linear"})
    if not d or d.get("retCode") != 0:
        _warn_once("universe", "Bybit tickers olinmadi — ro'yxat bo'sh")
        return []
    items = []
    for t in d["result"]["list"]:
        sym = t.get("symbol", "")
        if not sym.endswith("USDT") or excluded(sym):
            continue
        try:
            turn = float(t["turnover24h"])
        except (KeyError, ValueError):
            continue
        if lo <= turn <= hi:
            items.append((turn, sym))
    items.sort(reverse=True)
    return [s for _, s in items]
