"""
engine/xex.py  (v7.2)
Boshqa birjalar (Binance, OKX, Bitget, Gate) bilan SOLISHTIRISH. Signal baribir Bybit'da beriladi;
bu modul faqat tasdiq / ogohlantirish uchun ma'lumot beradi.

Nega yengil (Render bepul tarifi: 0.15 CPU):
  * Har birja uchun BITTA ommaviy ticker so'rovi (~500 coin) — har XEX_REFRESH_SECONDS (60 s) da.
    Coin-coin so'rov YO'Q. Narx snapshotlari xotirada (~30 daqiqa) saqlanadi.
  * Klaynlar (hajm tasdiqi) faqat AMD nomzodi 1-bosqichdan o'tganda (kam) olinadi.
  * Har bir birja alohida try/except ichida: biri ishlamasa (region bloki, 429, format o'zgardi) —
    qolganlari va bot ishlayveradi. Holati /settings va /xex da ko'rinadi.

Symbol moslash: Bybit '1000PEPEUSDT', Binance '1000PEPEUSDT', OKX 'PEPE-USDT-SWAP', Gate 'PEPE_USDT'.
Hammasi (core, mult) ga keltiriladi: narx 'mult' ga bo'linadi — shunda 1000x va oddiy tokenlar taqqoslanadi.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Deque, Dict, List, Optional, Tuple

import requests

import config as C

logger = logging.getLogger("nozik.xex")

ALL_EXCHANGES = ("binance", "okx", "bitget", "gate")
LABEL = {"bybit": "Bybit", "binance": "Binance", "okx": "OKX", "bitget": "Bitget", "gate": "Gate"}
HIST_SECONDS = 1200

_S = requests.Session()
_S.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8))

_MULT_RE = re.compile(r"(1(?:0{1,6}))?([A-Z0-9]+?)(1(?:0{1,6}))?")
_lock = threading.Lock()

# exch -> core -> {"sym": native symbol, "px": narx/mult, "turn": USDT, "chg24": %, "fund": % | None, "mult": int}
_TK: Dict[str, Dict[str, dict]] = {e: {} for e in ALL_EXCHANGES}
# core -> deque[(ts, {exch: px_norm})]
_HIST: Dict[str, Deque[Tuple[float, Dict[str, float]]]] = {}
STATE: Dict[str, dict] = {e: {"ok": False, "n": 0, "ts": 0.0, "err": "", "dur": 0.0, "fails": 0, "until": 0.0}
                          for e in ALL_EXCHANGES}
_LAST = {"ts": 0.0}


# ---------------------------------------------------------------- symbol
def split_symbol(sym: str) -> Tuple[str, int]:
    """'1000PEPEUSDT' -> ('PEPE', 1000); 'SHIB1000USDT' -> ('SHIB', 1000); 'BTCUSDT' -> ('BTC', 1)."""
    s = sym.upper()
    if s.endswith("USDT"):
        s = s[:-4]
    for sep in ("-", "_"):
        s = s.split(sep)[0]
    m = _MULT_RE.fullmatch(s)
    if not m:
        return s, 1
    pre, core, suf = m.group(1), m.group(2), m.group(3)
    mult = int(pre or suf or 1)
    if not core or core.isdigit():
        return s, 1
    return core, mult


def _f(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


class HttpError(RuntimeError):
    def __init__(self, code: int, retry: Optional[float] = None):
        super().__init__(f"HTTP {code}")
        self.code, self.retry = code, retry


def _get(url: str, params: Optional[dict] = None, timeout: int = 8):
    r = _S.get(url, params=params or {}, timeout=timeout, headers={"User-Agent": "nozik-bot/7.2"})
    if r.status_code != 200:
        raise HttpError(r.status_code, _f(r.headers.get("Retry-After")))
    return r.json()


# 418/429 (IP bloki / limit) va 403/451 (region bloki): shu birjaga so'rov vaqtincha to'xtatiladi —
# bloklangan IP'ga qayta-qayta so'rash blokni uzaytiradi. Kutish: 10 -> 20 -> 40 -> 60 daqiqa (Retry-After bo'lsa, shu).
_BAN_CODES = (418, 429, 403, 451)


def _penalize(name: str, e: Exception) -> None:
    if isinstance(e, HttpError) and e.code in _BAN_CODES:
        st = STATE[name]
        st["fails"] = st.get("fails", 0) + 1
        wait = max(e.retry or 0, min(3600, 600 * 2 ** (st["fails"] - 1)))
        st["until"] = time.time() + wait
        logger.warning(f"xex {name}: HTTP {e.code} — {int(wait // 60)} daqiqa pauza")


def paused(name: str) -> float:
    """Shu birja uchun qolgan pauza (soniya), yo'q bo'lsa 0."""
    return max(0.0, STATE[name].get("until", 0.0) - time.time())


# ---------------------------------------------------------------- parsers (sof funksiyalar — test qilinadi)
def parse_binance(tick, prem=None) -> Dict[str, dict]:
    fund = {}
    for r in (prem or []):
        v = _f(r.get("lastFundingRate"))
        if v is not None:
            fund[r.get("symbol")] = v * 100
    out: Dict[str, dict] = {}
    for r in tick or []:
        sym = r.get("symbol", "")
        if not sym.endswith("USDT") or "_" in sym:
            continue
        px, turn, chg = _f(r.get("lastPrice")), _f(r.get("quoteVolume")), _f(r.get("priceChangePercent"))
        if not px or px <= 0 or turn is None:
            continue
        _put(out, sym, px, turn, chg, fund.get(sym))
    return out


def parse_okx(data) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for r in (data or {}).get("data", []) or []:
        iid = r.get("instId", "")
        if not iid.endswith("-USDT-SWAP"):
            continue
        px, base_vol, o24 = _f(r.get("last")), _f(r.get("volCcy24h")), _f(r.get("open24h"))
        if not px or px <= 0 or base_vol is None:
            continue
        chg = (px / o24 - 1) * 100 if o24 and o24 > 0 else None
        _put(out, iid, px, base_vol * px, chg, None)          # volCcy24h = bazaviy coin miqdori (linear swap)
    return out


def parse_bitget(data) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for r in (data or {}).get("data", []) or []:
        sym = r.get("symbol", "")
        if not sym.endswith("USDT"):
            continue
        px = _f(r.get("lastPr"))
        turn = _f(r.get("usdtVolume"))
        if turn is None:
            turn = _f(r.get("quoteVolume"))
        chg = _f(r.get("change24h"))
        fund = _f(r.get("fundingRate"))
        if not px or px <= 0 or turn is None:
            continue
        _put(out, sym, px, turn, chg * 100 if chg is not None else None, fund * 100 if fund is not None else None)
    return out


def parse_gate(data) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for r in data or []:
        sym = r.get("contract", "")
        if not sym.endswith("_USDT"):
            continue
        px, turn = _f(r.get("last")), _f(r.get("volume_24h_quote"))
        chg, fund = _f(r.get("change_percentage")), _f(r.get("funding_rate"))
        if not px or px <= 0 or turn is None:
            continue
        _put(out, sym, px, turn, chg, fund * 100 if fund is not None else None)
    return out


def _put(out: Dict[str, dict], native: str, px: float, turn: float, chg, fund) -> None:
    core, mult = split_symbol(native)
    cur = out.get(core)
    if cur and cur["turn"] >= turn:                 # bir birjada core takrorlansa — oborot kattasi
        return
    out[core] = {"sym": native, "px": px / mult, "turn": turn, "chg24": chg, "fund": fund, "mult": mult}


# ---------------------------------------------------------------- yuklash
def _fetch_binance():
    tick = _get("https://fapi.binance.com/fapi/v1/ticker/24hr")
    try:
        prem = _get("https://fapi.binance.com/fapi/v1/premiumIndex")
    except Exception:
        prem = None
    return parse_binance(tick, prem)


def _fetch_okx():
    return parse_okx(_get("https://www.okx.com/api/v5/market/tickers", {"instType": "SWAP"}))


def _fetch_bitget():
    return parse_bitget(_get("https://api.bitget.com/api/v2/mix/market/tickers", {"productType": "USDT-FUTURES"}))


def _fetch_gate():
    return parse_gate(_get("https://api.gateio.ws/api/v4/futures/usdt/tickers"))


_FETCH = {"binance": _fetch_binance, "okx": _fetch_okx, "bitget": _fetch_bitget, "gate": _fetch_gate}


def enabled() -> List[str]:
    if not getattr(C, "XEX_ENABLED", True):
        return []
    names = [x.strip().lower() for x in str(getattr(C, "XEX_EXCHANGES", "binance,okx,bitget,gate")).split(",")]
    return [n for n in names if n in _FETCH]


def _one(name: str):
    t0 = time.time()
    left = paused(name)
    if left > 0:                                      # bloklangan IP'ga so'rov yubormaymiz
        return name, None, f"{STATE[name]['err'] or 'пауза'} · пауза ещё {int(left // 60) + 1} мин", 0.0
    try:
        data = _FETCH[name]()
        if not data:
            raise RuntimeError("bo'sh javob")
        STATE[name]["fails"], STATE[name]["until"] = 0, 0.0
        return name, data, "", time.time() - t0
    except Exception as e:
        _penalize(name, e)
        return name, None, str(e)[:80], time.time() - t0


def refresh(force: bool = False) -> bool:
    """Ommaviy tickerlarni yangilaydi (kesh XEX_REFRESH_SECONDS). Hech qachon xato ko'tarmaydi."""
    names = enabled()
    if not names:
        return False
    now = time.time()
    if not force and now - _LAST["ts"] < max(20, int(getattr(C, "XEX_REFRESH_SECONDS", 60))):
        return True
    if not _lock.acquire(blocking=False):            # boshqa oqim yangilayapti
        return True
    try:
        _LAST["ts"] = now
        with ThreadPoolExecutor(max_workers=len(names)) as ex:
            results = list(ex.map(_one, names))
        for name, data, err, dur in results:
            st = STATE[name]
            st["dur"] = round(dur, 1)
            if data is None:
                st["ok"] = False
                if paused(name) <= 0 or not st["err"]:
                    st["err"] = err
                elif "пауза" in err:
                    st["last_note"] = err
                continue
            st.update(ok=True, n=len(data), ts=now, err="")
            _TK[name] = data
        _snapshot(now)
        return any(STATE[n]["ok"] for n in names)
    except Exception as e:
        logger.warning(f"xex yangilash xatosi: {e}")
        return False
    finally:
        _lock.release()


def _snapshot(now: float) -> None:
    cores = set()
    for n in enabled():
        if STATE[n]["ok"]:
            cores.update(_TK[n].keys())
    for core in cores:
        px = {n: _TK[n][core]["px"] for n in enabled() if STATE[n]["ok"] and core in _TK[n]}
        if not px:
            continue
        h = _HIST.setdefault(core, deque())
        h.append((now, px))
        while h and h[0][0] < now - HIST_SECONDS:
            h.popleft()
    for core in list(_HIST):
        if core not in cores:
            del _HIST[core]


# ---------------------------------------------------------------- fon oqimi
_BG: Dict[str, Optional[threading.Thread]] = {"t": None}


def start_background() -> bool:
    """Ticker yangilashni alohida (daemon) oqimda ishga tushiradi — skanerlar tarmoqni kutmaydi."""
    if _BG["t"] and _BG["t"].is_alive():
        return False

    def loop():
        while True:
            try:
                if enabled():
                    refresh(force=True)
            except Exception as e:
                logger.warning(f"xex fon oqimi xatosi: {e}")
            time.sleep(max(20, int(getattr(C, "XEX_REFRESH_SECONDS", 60))))

    t = threading.Thread(target=loop, name="xex-refresh", daemon=True)
    t.start()
    _BG["t"] = t
    return True


# ---------------------------------------------------------------- so'rovlar
def _at(core: str, secs: float, now: float, tol: float):
    best, bd = None, tol + 1
    for ts, px in _HIST.get(core, ()):
        d = abs(ts - (now - secs))
        if d < bd:
            best, bd = px, d
    return best if bd <= tol else None


def moves(symbol: str, secs: int = 300, now: Optional[float] = None) -> Dict[str, float]:
    """Boshqa birjalarda oxirgi `secs` soniyadagi narx o'zgarishi (%): {exch: pct}. Tarix yo'q bo'lsa {}."""
    now = now or time.time()
    core, _ = split_symbol(symbol)
    h = _HIST.get(core)
    if not h:
        return {}
    cur = h[-1][1]
    old = _at(core, secs, h[-1][0], max(45, secs * 0.35))
    if not old:
        return {}
    out = {}
    for ex, p in cur.items():
        if ex in old and old[ex] > 0:
            out[ex] = (p / old[ex] - 1) * 100
    return out


def lookup(symbol: str) -> Dict[str, dict]:
    core, _ = split_symbol(symbol)
    return {n: _TK[n][core] for n in enabled() if STATE[n]["ok"] and core in _TK[n]}


def confirm_move(symbol: str, up: bool, bybit_ch5: float, bybit_ch15: float,
                 bybit_px: Optional[float] = None) -> Optional[dict]:
    """Bybit'dagi pump/dump boshqa birjalarda ham bormi?
    Qaytaradi {"n", "agree", "flat", "against", "prem", "line"} yoki None (ma'lumot yo'q/yetarli emas).
    Tarmoqqa chiqmaydi — faqat fon oqimi yig'gan xotira ma'lumotidan foydalanadi."""
    use15 = abs(bybit_ch15) / max(C.PUMP_MOVE_15M_PCT, 0.01) > abs(bybit_ch5) / max(C.PUMP_MOVE_5M_PCT, 0.01)
    secs = 900 if use15 else 300
    ref = bybit_ch15 if use15 else bybit_ch5
    mv = moves(symbol, secs)
    if not mv or abs(ref) < 0.05:
        return None
    sg = 1 if up else -1
    agree, flat, against = [], [], []
    for ex, pct in mv.items():
        r = pct * sg / (abs(ref))            # Bybit harakatining qancha ulushi shu birjada (yo'nalish bilan)
        (agree if r >= 0.5 else against if r <= -0.15 else flat).append((ex, pct))
    n = len(mv)
    info = lookup(symbol)
    prem = None
    others = [v["px"] for v in info.values()]
    if others and bybit_px:
        _, mult = split_symbol(symbol)
        avg = sum(others) / len(others)
        prem = (bybit_px / mult / avg - 1) * 100 if avg > 0 else None
    parts = []
    for ex, pct in sorted(mv.items()):
        mark = "✓" if (ex, pct) in agree else "✗" if (ex, pct) in against else "·"
        parts.append(f"{LABEL[ex]} {pct:+.1f}%{mark}")
    return {"n": n, "agree": agree, "flat": flat, "against": against, "prem": prem,
            "line": "Биржи: " + " · ".join(parts)}


def score_move(c: Optional[dict]) -> Tuple[int, Optional[str]]:
    """confirm_move natijasidan (ball tuzatishi, sabab matni). Ma'lumot bo'lmasa (0, None)."""
    if not c:
        return 0, None
    n, a, ag = c["n"], len(c["agree"]), len(c["against"])
    if n >= 2 and a >= max(2, (n + 1) // 2) and ag == 0:
        return int(C.XEX_BONUS), c["line"] + " — подтверждено"
    if n >= 2 and a == 0:
        return -int(C.XEX_PENALTY), c["line"] + " — только Bybit (риск локального пампа)"
    if n >= 1 and ag >= 1 and a == 0:
        return -int(C.XEX_PENALTY), c["line"] + " — другие биржи идут против"
    return 0, c["line"]


# ---------------------------------------------------------------- klaynlar (hajm tasdiqi)
Candle = Tuple[int, float, float, float, float, float]
_OKX_BAR = {"15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"}
_BITGET_GRAN = {"15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"}


def klines(exch: str, symbol: str, tf: str, limit: int = 100) -> Optional[List[Candle]]:
    """Yopilgan shamlar (eskidan yangiga), formatlanayotgan sham OLIB TASHLANGAN. Xatoda None."""
    info = lookup(symbol).get(exch)
    if not info or paused(exch) > 0:
        return None
    nat = info["sym"]
    try:
        if exch == "binance":
            d = _get("https://fapi.binance.com/fapi/v1/klines", {"symbol": nat, "interval": tf, "limit": limit})
            rows = [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in d]
        elif exch == "okx":
            d = _get("https://www.okx.com/api/v5/market/candles",
                     {"instId": nat, "bar": _OKX_BAR.get(tf, tf), "limit": min(limit, 300)})
            rows = [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
                    for r in d.get("data", [])]
        elif exch == "bitget":
            d = _get("https://api.bitget.com/api/v2/mix/market/candles",
                     {"symbol": nat, "productType": "usdt-futures",
                      "granularity": _BITGET_GRAN.get(tf, tf), "limit": min(limit, 200)})
            rows = [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
                    for r in d.get("data", [])]
        elif exch == "gate":
            d = _get("https://api.gateio.ws/api/v4/futures/usdt/candlesticks",
                     {"contract": nat, "interval": tf, "limit": limit})
            rows = [(int(r["t"]) * 1000, float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]),
                     float(r.get("sum") or r.get("v") or 0)) for r in d]
        else:
            return None
    except Exception as e:
        _penalize(exch, e)
        logger.debug(f"{exch} klines {symbol}: {e}")
        return None
    rows.sort(key=lambda x: x[0])                   # tartib — birjaga bog'liq emas
    return rows[:-1] if len(rows) > 1 else None


def volume_raw(symbol: str, tf: str, base_n: int, ex_list: Optional[List[str]] = None) -> Dict[str, dict]:
    """Har birja uchun: oxirgi 4 yopilgan shamdagi eng katta hajm / baza o'rtachasi va yo'nalish (up).
    {exch: {"ratio", "up"}}. Faqat AMD nomzodlari uchun chaqiriladi (kam so'rov). Birja javob bermasa — tushib qoladi."""
    names = ex_list or [n for n in enabled() if n in lookup(symbol)]
    out: Dict[str, dict] = {}

    def job(n):
        k = klines(n, symbol, tf, base_n + 12)
        if not k or len(k) < base_n + 4:
            return n, None
        bbase = sum(x[5] for x in k[-(base_n + 4):-4]) / base_n
        if bbase <= 0:
            return n, None
        return n, {"ratio": max(x[5] for x in k[-4:]) / bbase, "up": k[-1][4] > k[-4][4]}

    if not names:
        return out
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        for n, v in ex.map(job, names):
            if v:
                out[n] = v
    return out


def score_votes(raw: Dict[str, dict], side: str) -> Tuple[int, Optional[bool], str]:
    """(ball, umumiy natija True|False|None, matn). Ball +10 dan oshmaydi (EXTRA_SCORE_MAX mos).
    Bitta birja bo'lsa — eski Binance-only qoidasi bilan bir xil (+10 / -8 / 0)."""
    if not raw:
        return 0, None, ""
    votes = {}
    for e, v in raw.items():
        aligned = v["up"] if side == "LONG" else (not v["up"])
        ok = True if (v["ratio"] >= 1.5 and aligned) else False if (v["ratio"] < 1.0 or not aligned) else None
        votes[e] = (ok, v["ratio"])
    n = len(votes)
    yes = sum(1 for ok, _ in votes.values() if ok is True)
    no = sum(1 for ok, _ in votes.values() if ok is False)
    txt = " · ".join(f"{LABEL[e]} {'✓' if ok else '✗' if ok is False else '·'}x{r:.1f}" for e, (ok, r) in votes.items())
    if yes / n >= 0.5 and yes > no:
        return 10, True, f"Объём на биржах подтвердил: {txt}"
    if no / n >= 0.5 and no > yes:
        return -8, False, f"Объём на биржах не подтвердил: {txt}"
    return 0, None, f"Объём на биржах неоднозначен: {txt}"


# ---------------------------------------------------------------- holat (/settings, /xex)
def status_line() -> str:
    names = enabled()
    if not names:
        return "выкл"
    parts = []
    for n in names:
        st = STATE[n]
        parts.append(f"{LABEL[n]} {'✅ ' + str(st['n']) if st['ok'] else '❌'}")
    return " · ".join(parts)


def report(symbol: Optional[str] = None) -> str:
    refresh(force=True)
    lines = ["🌐 Сравнение бирж (фьючерсы USDT)"]
    for n in enabled():
        st = STATE[n]
        if st["ok"]:
            lines.append(f"✅ {LABEL[n]}: {st['n']} монет · {st['dur']} с")
        else:
            left = paused(n)
            extra = f" · пауза ещё {int(left // 60) + 1} мин (повтор не шлём, чтобы не продлить блок)" if left > 0 else ""
            lines.append(f"❌ {LABEL[n]}: {(st['err'] or 'нет данных').split(' · пауза')[0]}{extra}")
    if not enabled():
        lines.append("Выключено (XEX_ENABLED=0).")
    if symbol:
        sym = symbol.upper()
        info = lookup(sym)
        if not info:
            lines.append(f"\n{sym}: нет ни на одной из бирж.")
        else:
            lines.append(f"\n{sym}:")
            m5, m15 = moves(sym, 300), moves(sym, 900)
            for n, v in info.items():
                f = f" · funding {v['fund']:+.3f}%" if v.get("fund") is not None else ""
                a = f" · 5м {m5[n]:+.2f}%" if n in m5 else ""
                b = f" · 15м {m15[n]:+.2f}%" if n in m15 else ""
                lines.append(f"{LABEL[n]}: ${v['turn'] / 1e6:,.1f}M/24ч{f}{a}{b}")
    return "\n".join(lines)
