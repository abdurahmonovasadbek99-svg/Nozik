"""
signals/pump_detector.py
PUMP / DUMP DETEKTORI.

AMD "sweep'dan keyingi qaytish"ni qidiradi, shuning uchun to'g'ri yo'nalishda uchib ketgan
coinlarni ko'rmaydi. Bu modul aynan shularni ushlaydi: qisqa vaqtda keskin narx harakati
+ hajm sakrashi (+ OI o'sishi, bo'lsa).

Ikki bosqich (API yukini kam ushlash uchun):
  1) Har skanda BITTA so'rov: Bybit tickers (barcha coinlar). Xotirada ~25 daqiqalik narx/OI
     "snapshot"lari saqlanadi. Narxi 5/15 daqiqada chegaraning ~60% idan ko'p o'zgargan
     coinlar nomzod bo'ladi (eng ko'pi PUMP_MAX_CANDIDATES ta).
  2) Nomzodlar uchun 1m shamlar: hajm sakrashi, qaytish (retrace), "kech qolganlik" va
     ball (0-100) hisoblanadi. Ball PUMP_MIN_SCORE dan past bo'lsa — xabar yuborilmaydi.

Natijalar `signals` jadvaliga tf="pump" bilan yoziladi
va 5m shamlar bilan kuzatiladi (engine/evaluator.py, engine/sim.py qoidalari).

Muhim: bu impuls ogohlantirishi. Taxminiy SL = impuls yarmi, TP1 = 1R, TP2 = 2R.

Barcha funksiyalar sinxron. Async koddan: await asyncio.to_thread(...)
"""
from __future__ import annotations

import bisect
import gc
import logging
import math
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple

import config as C
from engine import db, sim
from engine.volatility import conflicts_with_btc_regime, get_btc_regime
from engine import bybit as A

logger = logging.getLogger("nozik.pump")

TF = "pump"                  # signals jadvalidagi tf yorlig'i
EVAL_INTERVAL = "5"          # kuzatuv shamlari (Bybit interval)
HIST_SECONDS = 25 * 60       # snapshot saqlash muddati
PRE_RATIO = 0.6              # nomzod bo'lish uchun chegaraning shuncha ulushi
IMPULSE_SL_FRAC = 0.5        # SL = impuls uzunligining yarmi
MAX_RETRACE = 0.40           # impulsning 40% idan ko'p qaytgan bo'lsa — endi aylanib ketgan

# sym -> deque[(ts, price, oi_value)]   (oi_value 0 = ma'lumot yo'q)
_HIST: Dict[str, Deque[Tuple[float, float, float]]] = {}
_MEM_SENT: Dict[Tuple[str, str], float] = {}     # DB ishlamasa zaxira cooldown
_DATA_LOCK = threading.RLock()                    # v8.4: _HIST/_TK ni scan oqimi va worker/to_thread oqimlari birgalikda ishlatadi
_TK: Dict[str, dict] = {}                         # sym -> {spread %, funding %} (tickers'dan, qo'shimcha so'rovsiz)
STATE = {"scans": 0, "first_ts": 0.0, "last_ts": 0.0, "universe": 0,
         "candidates": 0, "alerts": 0, "last_error": ""}


@dataclass
class Alert:
    symbol: str
    kind: str                 # "PUMP" | "DUMP"
    side: str                 # "LONG" | "SHORT" (impuls davomi g'oyasi)
    score: int
    entry: float
    sl: float
    tp1: float
    tp2: float
    rr1: float
    rr2: float
    risk_pct: float
    ts: int                   # 5m sham ochilish vaqti (ms) — evaluator uchun
    ch5: float = 0.0
    ch15: float = 0.0
    vol_x: float = 0.0
    peak_x: float = 0.0
    oi_chg: Optional[float] = None
    ext: float = 0.0
    retr: float = 0.0
    turn24: float = 0.0
    btc_conflict: bool = False
    breakout: Optional[bool] = None
    tp3: Optional[float] = None          # faqat kuchli impulsda
    rr3: Optional[float] = None
    trend: Optional[str] = None          # 1h trend: "up" | "down" | "flat" | None (ma'lumot yo'q)
    line_broken: Optional[bool] = None   # 1h trend chizig'i buzilganmi (None — chiziq yo'q/ma'lumot yo'q)
    corr: Optional[float] = None         # v6.4: BTC bilan korrelyatsiya (5m daromadlar)
    beta: Optional[float] = None
    resid: Optional[float] = None        # BTC ta'siri ayirilgan 5m/15m harakat (% , yo'nalish tomonida eng kattasi)
    spread: Optional[float] = None
    funding: Optional[float] = None      # %
    pressure: float = 0.0                # harakat tomonidagi sotib olish/sotish bosimi (-1..+1)
    ob_share: Optional[float] = None     # harakat tomonidagi orderbook ulushi (0..1)
    move_atr: float = 0.0
    taker: Optional[float] = None        # v6.9: harakat tomonidagi taker ulushi (0..1)
    crowd: Optional[float] = None        # v6.9: harakat tomonidagi akkaunt ulushi (L/S ratio)
    liq_with: float = 0.0                # v6.9: harakatni qo'llagan likvidatsiyalar (USD)
    liq_against: float = 0.0
    xex_line: str = ""                   # v7.2: boshqa birjalardagi harakat ("Binance +3.1%✓ · OKX +2.9%✓")
    reasons: List[str] = field(default_factory=list)
    candles: list = field(default_factory=list)      # grafik uchun oxirgi 1m shamlar (DB ga yozilmaydi)
    tf: str = TF


# ------------------------------------------------------------------ yuklash
def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def size_factor(turn: float) -> float:
    """v7.2: yirik coinlar sekin harakatlanadi — pump chegarasi (5m/15m %) oborotga qarab kamayadi.
    >=100M: x0.8, >=300M: x0.6, >=1B: x0.45, >=3B: x0.35. PUMP_SIZE_SCALE=0 bo'lsa — hammaga bir xil."""
    if not C.PUMP_SIZE_SCALE or not turn:
        return 1.0
    for lim, f in ((3e9, 0.35), (1e9, 0.45), (3e8, 0.6), (1e8, 0.8)):
        if turn >= lim:
            return f
    return 1.0


def fetch_tickers() -> Optional[List[dict]]:
    d = A._get("https://api.bybit.com/v5/market/tickers", {"category": "linear"})
    if not d or d.get("retCode") != 0:
        return None
    return d["result"]["list"]


def _update_history_unlocked(items: List[dict], now: float) -> List[Tuple[str, float, float]]:
    """Snapshotlarni yangilaydi. Qaytaradi: universe [(symbol, price, turnover24h)]."""
    uni: List[Tuple[str, float, float]] = []
    seen = set()
    for t in items:
        sym = t.get("symbol", "")
        if not sym.endswith("USDT") or A.excluded(sym):
            continue
        price, turn = _f(t.get("lastPrice")), _f(t.get("turnover24h"))
        if price <= 0 or not (C.PUMP_MIN_TURNOVER_USDT <= turn <= C.PUMP_MAX_TURNOVER_USDT):
            continue
        oi = _f(t.get("openInterestValue"))
        bid, ask = _f(t.get("bid1Price")), _f(t.get("ask1Price"))
        _TK[sym] = {
            "spread": ((ask - bid) / ((ask + bid) / 2) * 100) if bid > 0 and ask >= bid else None,
            "funding": (_f(t.get("fundingRate")) * 100) if t.get("fundingRate") not in (None, "") else None,
            "turn": turn,
        }
        h = _HIST.setdefault(sym, deque())
        h.append((now, price, oi))
        while h and h[0][0] < now - HIST_SECONDS:
            h.popleft()
        seen.add(sym)
        uni.append((sym, price, turn))
    for sym in list(_HIST):          # universe'dan chiqib ketganlarni tozalaymiz
        if sym not in seen:
            del _HIST[sym]
            _TK.pop(sym, None)
    return uni


def _update_history(items: List[dict], now: float) -> List[Tuple[str, float, float]]:
    with _DATA_LOCK:
        return _update_history_unlocked(items, now)


def _at(sym: str, secs_ago: float, now: float, tol: float):
    """secs_ago soniya oldingi snapshot (tol ichida eng yaqini) yoki None."""
    best, bd = None, tol + 1
    with _DATA_LOCK:
        snaps = list(_HIST.get(sym, ()))
    for snap in snaps:
        d = abs(snap[0] - (now - secs_ago))
        if d < bd:
            best, bd = snap, d
    return best if bd <= tol else None


def _prefilter(now: float, uni: List[Tuple[str, float, float]]) -> List[Tuple[float, str, float]]:
    out = []
    for sym, price, turn in uni:
        r = 0.0
        sf = size_factor(turn)
        h5, h15 = _at(sym, 300, now, 100), _at(sym, 900, now, 150)
        if C.PUMP_MOVE_3M_PCT > 0:            # v8.1: tez impuls (~3 daqiqa) — erta ushlash
            h3 = _at(sym, 180, now, 70)
            if h3 and h3[1] > 0:
                r = max(r, abs(price / h3[1] - 1) * 100 / (C.PUMP_MOVE_3M_PCT * sf))
        if h5 and h5[1] > 0:
            r = max(r, abs(price / h5[1] - 1) * 100 / (C.PUMP_MOVE_5M_PCT * sf))
        if h15 and h15[1] > 0:
            r = max(r, abs(price / h15[1] - 1) * 100 / (C.PUMP_MOVE_15M_PCT * sf))
        if r >= PRE_RATIO:
            out.append((r, sym, turn))
    out.sort(reverse=True)
    return out[:C.PUMP_MAX_CANDIDATES]


def _oi_change(sym: str, now: float) -> Optional[float]:
    """OI o'zgarishi (%) ~15 daqiqa (yo'q bo'lsa ~5 daqiqa) uchun. Ma'lumot yo'q bo'lsa None."""
    with _DATA_LOCK:
        cur = _HIST.get(sym)
        last = cur[-1] if cur else None
    if not last or last[2] <= 0:
        return None
    old = _at(sym, 900, now, 150) or _at(sym, 300, now, 100)
    if not old or old[2] <= 0:
        return None
    return (last[2] / old[2] - 1) * 100


def _base_volume(base: list) -> float:
    """Bazaviy 1m hajm: eng baland ~10% shamlar chiqarib tashlangan o'rtacha. Shunda oldingi
    pump/spike shamlari bazani "shishirib", keyingi haqiqiy sakrashni yashirib qo'ymaydi."""
    vs = sorted(x[5] for x in base)
    if not vs:
        return 0.0
    # v7.3: uzun oyna (>=100 sham) — eng baland PUMP_BASE_TRIM (30%) tashlanadi: soatlab davom etgan harakat bazani shishirmasin
    frac = float(C.PUMP_BASE_TRIM) if len(vs) >= 100 else 0.10
    k = max(1, int(len(vs) * frac))
    trimmed = vs[:-k]
    m = sum(trimmed) / len(trimmed) if trimmed else 0.0
    return m if m > 0 else sum(vs) / len(vs)


# ------------------------------------------------- v6.4: BTC beta / bosim / ATR
def _atr_robust(c: list, start: int, end: int, trim: float = 0.15) -> float:
    """v7.3: c[start:end] bo'yicha True Range o'rtachasi, eng katta `trim` ulushi tashlab yuboriladi.
    Uzoq davom etgan harakatda ATR \"shishib\" ketmasligi uchun oyna harakatdan ancha oldin boshlanadi."""
    trs = []
    for k in range(max(1, start), end):
        x, pc = c[k], c[k - 1][4]
        trs.append(max(x[2] - x[3], abs(x[2] - pc), abs(x[3] - pc)))
    if not trs:
        return 0.0
    trs.sort()
    cut = int(len(trs) * trim)
    kept = trs[:len(trs) - cut] if cut and len(trs) - cut >= 5 else trs
    return sum(kept) / len(kept)


def win_len() -> int:
    """v7.3: evaluate() ga beriladigan 1m shamlar soni (baza oynasi + 5 + zaxira)."""
    return max(60, int(C.PUMP_BASE_MINUTES) + 30)


def _atr_range(c: list, start: int, end: int) -> float:
    """c[start:end] shamlar bo'yicha o'rtacha True Range (start >= 1)."""
    s, n = 0.0, 0
    for k in range(max(1, start), end):
        x, pc = c[k], c[k - 1][4]
        s += max(x[2] - x[3], abs(x[2] - pc), abs(x[3] - pc))
        n += 1
    return s / n if n else 0.0


def _pressure(cs: list) -> float:
    """Sotib olish/sotish bosimi (-1..+1): hajm * (yopilish joyi diapazonda). Haqiqiy taker/CVD ma'lumoti
    1m shamda yo'q — bu uning sham bo'yicha taxminiy o'rnini bosadi."""
    num = den = 0.0
    for x in cs:
        rng, v = x[2] - x[3], x[5]
        if rng > 0 and v > 0:
            num += v * (2 * (x[4] - x[3]) / rng - 1)
            den += v
    return num / den if den > 0 else 0.0


def btc_context(btc1: Optional[list], btc5: Optional[list], coin5: Optional[list],
                skip_last: int = 6, n: int = 100) -> Optional[dict]:
    """Coinning BTC bilan korrelyatsiyasi va betasi (5m FOIZ o'zgarishlari, narxning o'zi emas).
    btc5 / coin5 — faqat YOPILGAN shamlar. Oxirgi `skip_last` ta (~30 daq.) tashlanadi, shunda
    pumpning o'zi korrelyatsiyani buzmaydi. Yetarli ma'lumot yo'q bo'lsa None."""
    if not btc1 or not btc5 or not coin5:
        return None
    bc = {x[0]: x[4] for x in btc5}
    cc = {x[0]: x[4] for x in coin5}
    ts = sorted(t for t in cc if t in bc and (t - 300000) in cc and (t - 300000) in bc)
    ts = ts[:-skip_last] if skip_last else ts
    ts = ts[-n:]
    if len(ts) < 40:
        return None
    rc = [cc[t] / cc[t - 300000] - 1 for t in ts]
    rb = [bc[t] / bc[t - 300000] - 1 for t in ts]
    mc, mb = sum(rc) / len(rc), sum(rb) / len(rb)
    cov = sum((a - mc) * (b - mb) for a, b in zip(rc, rb)) / (len(rc) - 1)
    vb = sum((b - mb) ** 2 for b in rb) / (len(rb) - 1)
    vc = sum((a - mc) ** 2 for a in rc) / (len(rc) - 1)
    if vb <= 0 or vc <= 0:
        return None
    corr = cov / math.sqrt(vb * vc)
    beta = max(-3.0, min(3.0, cov / vb))
    return {"corr": corr, "beta": beta, "n": len(ts), "c1": btc1}


def _btc_move(btc1: Optional[list], t0_ms: int) -> Optional[float]:
    """BTC ning t0 (1m sham ochilish vaqti) dan hozirgacha harakati, %. Topilmasa None."""
    if not btc1:
        return None
    for x in btc1:
        if x[0] == t0_ms and x[1] > 0:
            return (btc1[-1][4] / x[1] - 1) * 100
    return None


# ------------------------------------------------------------------- tahlil
def _is_breakout(c5: list, price: float, up: bool) -> Optional[bool]:
    """Narx oxirgi N soatlik 5m diapazon chegarasini (oxirgi 30 daqiqa impulsisiz) buzganmi?
    Ma'lumot yetarli bo'lmasa None (noma'lum)."""
    n = C.PUMP_BREAKOUT_HOURS * 12
    prior = c5[-(n + 6):-6] if c5 else []
    if len(prior) < 24:
        return None
    return price > max(x[2] for x in prior) if up else price < min(x[3] for x in prior)


def _ema(vals: list, n: int) -> float:
    k = 2.0 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def _swings(c: list, high: bool, k: int = 2) -> List[Tuple[int, float]]:
    """Tasdiqlangan swing nuqtalar (k ta sham chap/o'ngda). [(index, narx)]"""
    out = []
    for i in range(k, len(c) - k):
        v = c[i][2] if high else c[i][3]
        ok = True
        for j in range(i - k, i + k + 1):
            if j == i:
                continue
            if j < i:      # chapda qat'iy katta/kichik bo'lsa — swing emas; o'ngda teng bo'lsa ham emas (dublikat oldini olish)
                bad = (c[j][2] > v) if high else (c[j][3] < v)
            else:
                bad = (c[j][2] >= v) if high else (c[j][3] <= v)
            if bad:
                ok = False
                break
        if ok:
            out.append((i, v))
    return out


def trend_ctx(c1h: Optional[list], price: float, up: bool) -> Optional[dict]:
    """1h kontekst: EMA20/EMA50 yo'nalishi va trend chizig'i (oxirgi 2 ta swing).
    LONG uchun — pasayuvchi qarshilik chizig'i (lower highs); SHORT uchun — o'suvchi qo'llab-quvvatlash
    chizig'i (higher lows). `c1h` — faqat YOPILGAN 1h shamlar (eskidan yangiga).
    Ma'lumot yetarli bo'lmasa None."""
    if not c1h or len(c1h) < 55:
        return None
    c = c1h[-120:]
    closes = [x[4] for x in c]
    e20, e50 = _ema(closes, 20), _ema(closes, 50)
    gap = (e20 / e50 - 1) * 100 if e50 > 0 else 0.0
    trend = "up" if gap > 0.3 else "down" if gap < -0.3 else "flat"
    against = (trend == "down" and up) or (trend == "up" and not up)

    line, broken = None, None
    sw = _swings(c, high=up)
    prev = [q for q in sw[:-1] if sw and q[0] <= sw[-1][0] - 3]
    if sw and prev:
        (i1, v1), (i2, v2) = prev[-1], sw[-1]
        descending_ok = (v2 < v1) if up else (v2 > v1)     # lower highs / higher lows
        if descending_ok:
            n_now = len(c)                                   # hozirgi (shakllanayotgan) shamning indeksi
            line = v2 + (v2 - v1) / (i2 - i1) * (n_now - i2)
            buf = C.PUMP_LINE_BUFFER                         # v6.6: 1% bufer
            broken = price > line * (1 + buf) if up else price < line * (1 - buf)
    return {"trend": trend, "gap": gap, "against": against, "line": line, "broken": broken}


def evaluate(symbol: str, c: list, oi_chg: Optional[float] = None, regime: str = "neutral",
             turn24: float = 0.0, now_ms: Optional[int] = None,
             c5: Optional[list] = None, c1h: Optional[list] = None,
             btc: Optional[dict] = None, tk: Optional[dict] = None, ob: Optional[float] = None,
             ctx: Optional[dict] = None, xc: Optional[dict] = None) -> dict:
    """1m shamlar (eskidan yangiga, oxirgisi — shakllanayotgan) bo'yicha tekshiradi.
    Qaytaradi: {"alert": Alert|None, "reject": sabab|None, "m": ko'rsatkichlar}.
    v6.4: btc (btc_context natijasi), tk (spread/funding) va ob (orderbook ulushi) ixtiyoriy — None bo'lsa
    tegishli filtr o'tkazib yuboriladi (backtest/1-bosqich).
    Sof funksiya (tarmoqsiz) — test va /pd_check uchun ham ishlatiladi."""
    sf = size_factor(turn24 or ((tk or {}).get("turn") or 0.0))      # v7.2: yirik coinlar uchun past chegara
    T5, T15, VX = C.PUMP_MOVE_5M_PCT * sf, C.PUMP_MOVE_15M_PCT * sf, C.PUMP_VOL_X
    T3 = C.PUMP_MOVE_3M_PCT * sf
    m: dict = {"symbol": symbol, "size_f": sf, "t5": T5, "t15": T15, "t3": T3}
    if not c or len(c) < 50:
        return {"alert": None, "reject": "недостаточно истории 1m", "m": m}

    # v8.1: yumshoq rejim — ilgari qat'iy rad etilgan shartlar endi ballni kamaytiradi (signal o'tkazib yuborilmaydi)
    soft = bool(C.PUMP_SOFT)
    penalty = 0.0
    pen_reasons: List[str] = []

    def _gate(msg: str, pts: float):
        """Qat'iy rejimda — rad etadi (dict qaytaradi). Yumshoq rejimda — ballni `pts` ga kamaytiradi (None)."""
        nonlocal penalty
        if soft:
            penalty += pts
            pen_reasons.append(f"−{pts:g}: {msg}")
            return None
        return {"alert": None, "reject": msg, "m": m}

    price = c[-1][4]
    last5, last15, last30 = c[-5:], c[-15:], c[-30:]
    nb = max(40, min(int(C.PUMP_BASE_MINUTES), len(c) - 5))      # v7.3: baza 40 daq. -> PUMP_BASE_MINUTES (120)
    base = c[-(5 + nb):-5]
    ch5 = (price / last5[0][1] - 1) * 100
    ch15 = (price / last15[0][1] - 1) * 100
    ch3 = (price / c[-3][1] - 1) * 100
    r5, r15 = abs(ch5) / T5, abs(ch15) / T15
    r3 = abs(ch3) / T3 if T3 > 0 else 0.0
    m.update(price=price, ch5=ch5, ch15=ch15, ch3=ch3)
    if max(r5, r15, r3) < 1:
        return {"alert": None, "reject": f"движение ниже порога ({ch5:+.1f}% / 5м, {ch15:+.1f}% / 15м)", "m": m}

    # v8.1: tez impuls — 3 daqiqada kuchli harakat (5m/15m hali chegaraga yetmagan bo'lsa ham)
    fast = r3 > max(r5, r15) and r3 >= 1
    # 5m va 15m qarama-qarshi bo'lib, 15m kattaroq bo'lsa — bu pump/dump emas, ehtimol qaytish/korreksiya
    if not fast and ch5 * ch15 < 0 and r15 > r5:
        return {"alert": None, "reject": f"направления 5м и 15м расходятся ({ch5:+.1f}% / {ch15:+.1f}%)", "m": m}
    # v8.2: 5m 15m harakatiga QARSHI bo'lsa va 15m harakat katta bo'lsa — bu pump/dump emas, otskok (EVAA: 5m +4.2% / 15m -4.7%)
    if C.PUMP_COUNTER15_FRAC > 0 and ch5 * ch15 < 0 and r15 >= C.PUMP_COUNTER15_FRAC and abs(ch5) < abs(ch15) * 1.2:
        return {"alert": None, "reject": f"отскок против 15м ({ch5:+.1f}% / 5м против {ch15:+.1f}% / 15м)", "m": m}
    up = (ch3 > 0) if fast else ((ch5 if r5 >= r15 else ch15) > 0)
    side, kind = ("LONG", "PUMP") if up else ("SHORT", "DUMP")
    m["fast"] = fast

    # --- hajm
    base_v = _base_volume(base)
    if base_v <= 0:
        return {"alert": None, "reject": "нет базового объёма", "m": m}
    vol_x = (sum(x[5] for x in last5) / 5) / base_v
    if fast:                                   # tez impulsda hajm oxirgi 3 shamdan baholanadi va ko'proq talab qilinadi
        vol_x = max(vol_x, (sum(x[5] for x in c[-3:]) / 3) / base_v)
        VX = max(VX, C.PUMP_FAST_VOL_X)
    peak_x = max(x[5] for x in last5) / base_v
    win_turn = sum(x[5] * x[4] for x in last5)
    m.update(vol_x=vol_x, peak_x=peak_x, win_turn=win_turn)
    if vol_x < VX:
        return {"alert": None, "reject": f"объём x{vol_x:.1f} < x{VX:g}", "m": m}
    if win_turn < C.PUMP_MIN_WINDOW_TURNOVER_USDT:
        return {"alert": None, "reject": f"оборот за 5 мин мал ({win_turn:,.0f} USDT) — неликвид", "m": m}

    # --- v6.4: spread (tickers) va ATR bilan normallashtirilgan harakat
    spread = tk.get("spread") if tk else None
    funding = tk.get("funding") if tk else None
    if spread is not None:
        m["spread"] = spread
        if C.PUMP_MAX_SPREAD_PCT > 0 and spread > C.PUMP_MAX_SPREAD_PCT:
            return {"alert": None, "reject": f"спред {spread:.2f}% > {C.PUMP_MAX_SPREAD_PCT:g}% — неликвидный стакан", "m": m}
    # v7.3: ATR harakatdan ancha OLDINGI oynadan (PUMP_ATR_WINDOW daq.), eng katta 15-30% TR tashlanadi
    atr_base = _atr_robust(c, len(c) - 5 - max(14, int(C.PUMP_ATR_WINDOW)), len(c) - 5,
                           0.30 if C.PUMP_ATR_WINDOW >= 60 else 0.15)
    move_atr = 0.0
    if atr_base > 0:
        # v8.4: 1m ATR ni harakat davomiyligining sqrt'iga ko'paytiramiz (5m->sqrt5, 15m->sqrt15, 3m->sqrt3)
        move_atr = max(abs(price - last5[0][1]) / (atr_base * math.sqrt(5)),
                       abs(price - last15[0][1]) / (atr_base * math.sqrt(15)),
                       abs(price - c[-3][1]) / (atr_base * math.sqrt(3)))
        m["move_atr"] = move_atr
        if C.PUMP_MIN_ATR_MULT > 0 and move_atr < C.PUMP_MIN_ATR_MULT:
            msg = f"движение всего {move_atr:.1f}×ATR < {C.PUMP_MIN_ATR_MULT:g}×ATR — шум"
            if soft and move_atr >= 0.6 * C.PUMP_MIN_ATR_MULT:
                _gate(msg, 6)
            else:
                return {"alert": None, "reject": msg, "m": m}

    # --- kech qolganlik (30 daqiqadagi umumiy yurish)
    lo30, hi30 = min(x[3] for x in last30), max(x[2] for x in last30)
    ext = (price / lo30 - 1) * 100 if up else (hi30 / price - 1) * 100
    m["ext"] = ext
    if ext > C.PUMP_MAX_EXT_PCT:
        return {"alert": None, "reject": f"уже ушла на {ext:.0f}% за 30 мин — поздно", "m": m}

    # --- v6.4: BTC beta / residual (BTC ta'siri ayirilgan harakat) va korrelyatsiyaga mos BTC filtri
    corr = beta = resid = None
    corr_w = 1.0                      # BTC rejimiga qarshi jarima koeffitsienti (corr noma'lum bo'lsa — to'liq, eski xatti-harakat)
    rres = None
    if btc and btc.get("corr") is not None and C.PUMP_USE_BTC_BETA:
        corr, beta = btc["corr"], btc["beta"]
        corr_w = 1.0 if corr >= C.PUMP_CORR_HIGH else 0.5 if corr >= C.PUMP_CORR_LOW else 0.0
        b5m, b15m = _btc_move(btc.get("c1"), last5[0][0]), _btc_move(btc.get("c1"), last15[0][0])
        m.update(corr=corr, beta=beta, btc5=b5m)
        sg = 1 if up else -1
        if corr_w > 0 and b5m is not None and C.PUMP_BTC_FLASH_PCT > 0 and corr >= C.PUMP_CORR_HIGH \
                and b5m * sg <= -C.PUMP_BTC_FLASH_PCT:
            r_ = _gate(f"BTC резко против ({b5m:+.2f}% / 5м), корреляция {corr:.2f}", 10)
            if r_:
                return r_
        if corr_w > 0 and b5m is not None:
            r5 = (ch5 - beta * b5m) * sg
            r15 = ((ch15 - beta * b15m) * sg) if b15m is not None else None
            rres = max(r5 / T5, (r15 / T15) if r15 is not None else -9)
            resid = max(r5, r15 if r15 is not None else -9) * sg
            m.update(resid=resid, rres=rres)
            if C.PUMP_RESID_MIN_RATIO > 0 and rres < C.PUMP_RESID_MIN_RATIO:
                msg = (f"движение объясняется BTC (β {beta:.1f}, corr {corr:.2f}): "
                       f"собственное {rres * 100:.0f}% порога < {C.PUMP_RESID_MIN_RATIO * 100:.0f}%")
                if soft and rres >= 0.3 * C.PUMP_RESID_MIN_RATIO:
                    _gate(msg, 8)
                else:
                    return {"alert": None, "reject": msg, "m": m}

    # --- impuls va qaytish. v8.1: toza impuls topilmasa qisqaroq oynalar (15 -> 8 -> 5 daq.) sinab ko'riladi:
    # V-shakl (avval tushib, keyin uchgan) pump/dump ilgari "чистого импульса нет" deb o'tkazib yuborilardi.
    iw, i_lo, i_hi = None, 0, 0
    for n_w in (15, 8, 5):
        w = c[-n_w:]
        a_lo = min(range(len(w)), key=lambda i: w[i][3])
        a_hi = max(range(len(w)), key=lambda i: w[i][2])
        if (up and a_lo <= a_hi) or ((not up) and a_hi <= a_lo):
            iw, i_lo, i_hi = w, a_lo, a_hi
            break
    if iw is None:
        return {"alert": None, "reject": "нет чистого импульса " + ("вверх" if up else "вниз"), "m": m}
    if up:
        start, peak = iw[i_lo][3], iw[i_hi][2]
        imp = peak - start
        retr = (peak - price) / imp if imp > 0 else 1.0
    else:
        start, peak = iw[i_hi][2], iw[i_lo][3]
        imp = start - peak
        retr = (price - peak) / imp if imp > 0 else 1.0
    m["retr"] = retr
    if imp <= 0:
        return {"alert": None, "reject": "нет импульса", "m": m}
    max_ret = 0.5 if soft else MAX_RETRACE
    if retr > max_ret:
        return {"alert": None, "reject": f"откат {retr * 100:.0f}% импульса — уже разворачивается", "m": m}

    # --- v6.4: qarshi soya (rad etilish): oxirgi 2 shamda uzun teskari soya
    if C.PUMP_MAX_WICK_FRAC > 0 and atr_base > 0:
        for x in c[-2:]:
            rng = x[2] - x[3]
            if rng < 0.8 * atr_base:
                continue
            wick = (x[2] - max(x[1], x[4])) if up else (min(x[1], x[4]) - x[3])
            if wick / rng > C.PUMP_MAX_WICK_FRAC:
                r_ = _gate(f"длинная {'верхняя' if up else 'нижняя'} тень "
                           f"({wick / rng * 100:.0f}% свечи) — отторжение уровня", 5)
                if r_:
                    return r_
                break

    # --- vertikal "blow-off" cho'qqiga kirmaslik: impuls zinapoya (kamida bir oz orqaga qaytish) bo'lishi kerak.
    # Yo'l bo'yicha eng chuqur orqaga qaytish (running extreme'dan) impulsning PUMP_MIN_PULLBACK ulushidan kam bo'lsa —
    # bu bitta vertikal chiziq: odatda darhol 40-60% qaytadi va SL uriladi.
    if up:
        run, dd = iw[i_lo][2], 0.0
        for x in iw[i_lo + 1:]:
            dd = max(dd, run - x[3])
            run = max(run, x[2])
    else:
        run, dd = iw[i_hi][3], 0.0
        for x in iw[i_hi + 1:]:
            dd = max(dd, x[2] - run)
            run = min(run, x[3])
    pb = dd / imp
    m["pullback"] = pb
    if C.PUMP_STRICT and C.PUMP_MIN_PULLBACK > 0 and pb < C.PUMP_MIN_PULLBACK:
        r_ = _gate(f"вертикальный всплеск без отката ({pb * 100:.0f}% < "
                   f"{C.PUMP_MIN_PULLBACK * 100:.0f}%) — вход на пике", C.PUMP_VERT_PENALTY)
        if r_:
            return r_

    # --- daraja: SL = impulsning yarmi + ATR bufer (stop-hunt shovqini), TP1 = 1R, TP2 = 2R
    atr = sum(max(x[2] - x[3], abs(x[2] - c[k - 1][4]), abs(x[3] - c[k - 1][4]))
              for k, x in enumerate(c[-14:], start=len(c) - 14)) / 14
    struct = abs(price - (min(x[3] for x in c[-10:]) if up else max(x[2] for x in c[-10:])))
    risk = max(IMPULSE_SL_FRAC * imp, struct) + C.PUMP_SL_ATR * atr
    risk_pct = risk / price * 100
    m["risk_pct"] = risk_pct
    if risk_pct > C.PUMP_MAX_RISK_PCT:
        return {"alert": None, "reject": f"риск {risk_pct:.1f}% > {C.PUMP_MAX_RISK_PCT:g}% — слишком растянуто", "m": m}
    if risk_pct < max(0.2, 0.5 * sf):
        return {"alert": None, "reject": f"риск {risk_pct:.2f}% слишком мал", "m": m}
    sgn = 1 if up else -1
    sl, tp1, tp2 = price - sgn * risk, price + sgn * risk, price + sgn * 2 * risk
    cost_r = sim.cost_r(price, sl, C.FEE_PCT, C.SLIPPAGE_PCT)
    m["cost_r"] = cost_r
    if cost_r > C.PUMP_MAX_COST_R:
        return {"alert": None, "reject": f"издержки {cost_r:.2f}R > {C.PUMP_MAX_COST_R:.2f}R — "
                                         f"стоп слишком близко, комиссия съедает прибыль", "m": m}

    # --- qat'iy rejim: faqat aniq, davom etayotgan harakat
    n_dir = sum(1 for x in c[-4:] if (x[4] > x[1]) == up)
    breakout = _is_breakout(c5, price, up) if c5 else None
    pr = _pressure(last5)
    aligned_p = pr if up else -pr
    m["pressure"] = aligned_p
    m["breakout"] = breakout
    if C.PUMP_STRICT:
        checks = []
        if n_dir < 3 or (c[-2][4] > c[-2][1]) != up:
            checks.append(("нет продолжения: свечи не в сторону движения", 4))
        if aligned_p < C.PUMP_MIN_PRESSURE:
            checks.append((f"давление {'покупателей' if up else 'продавцов'} слабое ({aligned_p:+.2f} < {C.PUMP_MIN_PRESSURE:g})", 5))
        if oi_chg is not None and oi_chg <= -2.0:
            checks.append((f"OI {oi_chg:+.1f}% — это закрытие позиций, а не новый спрос", 6))
        if breakout is False:
            checks.append((f"нет пробоя диапазона за {C.PUMP_BREAKOUT_HOURS} ч (локальный всплеск)", 5))
        for msg_, pts_ in checks:
            r_ = _gate(msg_, pts_)
            if r_:
                return r_

    # --- 1h trend / trend chizig'i: trendga qarshi pump/dump — ko'pincha "dead cat bounce" (SL shundan)
    # v7.3: c1h is None = 1h hali olinmagan (1-bosqich / olib bo'lmadi) -> trend tekshiruvi 2-bosqichga qoladi.
    # Oldin None ham "ma'lumot yo'q" deb rad etilardi va 2-bosqichga HECH QAYSI nomzod o'tmasdi (jonli signal yo'q edi).
    tc = trend_ctx(c1h, price, up) if (C.PUMP_TREND_FILTER and c1h) else None
    newcoin = False
    if C.PUMP_TREND_FILTER and C.PUMP_REQUIRE_TREND_DATA and c1h is not None and not tc:
        if not C.PUMP_NEWCOIN_ALLOW:
            return {"alert": None, "reject": "нет данных 1ч для проверки тренда (новый коин)", "m": m}
        newcoin = True                # yangi listing: 1h tarix <55 sham — signal beriladi, lekin ball kamayadi
        m["newcoin"] = True
    if tc:
        m.update(trend=tc["trend"], line_broken=tc["broken"])
        line_txt = "нисходящей" if up else "восходящей"
        if soft:
            # v8.1: 1h trendga qarshi pump/dump (ayniqsa dump'lar) ko'pincha eng kuchli harakatlar — rad etilmaydi, ball kamayadi
            if tc["against"] and C.PUMP_TREND_HARD and not (C.PUMP_ALLOW_REVERSAL and tc["broken"]):
                # v8.3: 1h trendga qarshi signal yumshoq rejimda ham BLOKLANADI (chiziq buzilib, reversal ruxsat bo'lsa — o'tadi)
                return {"alert": None, "reject": f"против 1ч тренда (EMA20/50 {tc['gap']:+.1f}%) — жёсткий фильтр тренда", "m": m}
            if tc["against"]:
                pts_ = C.PUMP_TREND_BROKEN_PENALTY if tc["broken"] else C.PUMP_TREND_AGAINST_PENALTY   # v8.3: 5/9 -> 12/25
                penalty += pts_
                pen_reasons.append(f"−{pts_}: против 1ч тренда (EMA20/50 {tc['gap']:+.1f}%)"
                                   + (", линия тренда пробита" if tc["broken"] else ""))
            elif tc["line"] is not None and tc["broken"] is False:
                penalty += 3
                pen_reasons.append(f"−3: цена не пробила {line_txt} линию тренда 1ч")
        else:
            if tc["against"] and not C.PUMP_ALLOW_REVERSAL:
                return {"alert": None, "reject": f"против 1ч тренда (EMA20/50 {tc['gap']:+.1f}%) — развороты отключены", "m": m}
            if tc["line"] is not None and tc["broken"] is False:
                return {"alert": None, "reject": f"против 1ч тренда: цена не пробила {line_txt} линию тренда", "m": m}
            if tc["against"] and tc["line"] is None:
                return {"alert": None, "reject": f"против 1ч тренда (EMA20/50 {tc['gap']:+.1f}%), линии тренда для пробоя нет", "m": m}

    # --- ball
    reasons: List[str] = []
    score = 30.0                      # v6.4: 35 -> 30 (yangi ball omillari qo'shildi)
    mr = max(r5, r15, r3)
    score += min(20.0, 10 + (mr - 1) * 10)
    reasons.append(f"Движение {ch5:+.1f}% / 5м, {ch15:+.1f}% / 15м")
    if fast:
        reasons.append(f"⚡ Быстрый импульс {ch3:+.1f}% за 3м")
    vr = vol_x / VX
    score += min(20.0, 10 + (vr - 1) * 10)
    reasons.append(f"Объём x{vol_x:.1f} (пик x{peak_x:.1f})")
    if oi_chg is not None:
        if oi_chg >= 1.0:
            score += 10
            reasons.append(f"OI {oi_chg:+.1f}% — новые позиции")
        elif oi_chg <= -1.0:
            score -= 5
            reasons.append(f"OI {oi_chg:+.1f}% — закрытие позиций (движение слабее)")
        else:
            reasons.append(f"OI {oi_chg:+.1f}%")
    if 0.05 <= retr <= 0.30:
        score += 5
        reasons.append(f"Откат {retr * 100:.0f}% и продолжение")
    if n_dir >= 3:
        score += 5
    if breakout:
        score += 10
        reasons.append(f"Пробой диапазона {C.PUMP_BREAKOUT_HOURS} ч")
    if ext > 0.6 * C.PUMP_MAX_EXT_PCT:
        score -= 10
        reasons.append(f"Уже ушла {ext:.0f}% за 30 мин")
    if tc:
        if not tc["against"]:
            if tc["trend"] != "flat":
                score += 8
                reasons.append("По 1ч тренду")
            if tc["broken"]:
                score += 4
                reasons.append("Пробой линии тренда 1ч")
        elif not soft:
            score -= 5
            reasons.append("Разворот: против 1ч EMA, но линия тренда пробита")
    if newcoin:
        score -= C.PUMP_NEWCOIN_PENALTY
        reasons.append(f"Новый коин: нет 1ч истории для тренда (−{C.PUMP_NEWCOIN_PENALTY:g})")
    if aligned_p >= 0.35:
        score += 5
        reasons.append(f"Давление {'покупателей' if up else 'продавцов'} {aligned_p:+.2f}")
    if rres is not None and rres >= 1.0:
        score += 5
        reasons.append(f"Собственное движение (без BTC) {resid:+.1f}%")
    if funding is not None:
        m["funding"] = funding
        if (up and funding >= C.PUMP_FUNDING_EXTREME) or ((not up) and funding <= -C.PUMP_FUNDING_EXTREME):
            score -= 8
            reasons.append(f"Funding {funding:+.2f}% — толпа уже в этой стороне")
    if ob is not None:
        m["ob_share"] = ob
        if ob >= C.PUMP_OB_GOOD:
            score += 5
            reasons.append(f"Стакан за движение ({ob * 100:.0f}%)")
        elif ob <= C.PUMP_OB_BAD:
            score -= 5
            reasons.append(f"Стакан против ({ob * 100:.0f}%)")
    # --- v6.9: haqiqiy taker hajmi, L/S ratio, likvidatsiyalar (ctx None bo'lsa — o'tkaziladi)
    if ctx:
        tk_s, crowd, lw, la = ctx.get("taker"), ctx.get("crowd"), ctx.get("liq_with", 0.0), ctx.get("liq_against", 0.0)
        if tk_s is not None:
            m["taker"] = tk_s
            if C.PUMP_STRICT and tk_s <= C.PUMP_TAKER_REJECT:
                r_ = _gate(f"тейкеры против движения: {tk_s * 100:.0f}% "
                           f"{'покупают' if up else 'продают'} (≤{C.PUMP_TAKER_REJECT * 100:.0f}%)", 8)
                if r_:
                    return r_
            if tk_s >= C.PUMP_TAKER_GOOD:
                score += 5
                reasons.append(f"Тейкеры {tk_s * 100:.0f}% {'покупают' if up else 'продают'}")
            elif tk_s <= C.PUMP_TAKER_BAD:
                score -= 6
                reasons.append(f"Тейкеры слабо за движение ({tk_s * 100:.0f}%)")
        if crowd is not None:
            m["crowd"] = crowd
            if crowd >= C.PUMP_LS_CROWDED:
                score -= 4
                reasons.append(f"Толпа уже {crowd * 100:.0f}% в эту сторону")
            elif crowd <= C.PUMP_LS_FUEL:
                score += 3
                reasons.append(f"Большинство аккаунтов против ({(1 - crowd) * 100:.0f}%) — топливо для сквиза")
        if ctx.get("liq_ok"):
            m["liq"] = (lw, la)
            if lw >= C.PUMP_LIQ_MIN_USD:
                score += 5
                reasons.append(f"Ликвидации {'шортов' if up else 'лонгов'} ${lw / 1000:.0f}k")
            elif la >= C.PUMP_LIQ_MIN_USD and la > lw:
                score -= 5
                reasons.append(f"Ликвидации против движения ${la / 1000:.0f}k")
    # --- v7.2: boshqa birjalar — harakat u yerda ham bormi?
    xex_line = ""
    if xc:
        from engine import xex
        xadj, xtxt = xex.score_move(xc)
        m["xex"] = xc.get("line", "")
        xex_line = xc.get("line", "").replace("Биржи: ", "", 1)
        if (C.XEX_REJECT_ONLY_BYBIT and C.PUMP_STRICT and xc["n"] >= 2 and not xc["agree"]):
            return {"alert": None, "reject": "движение только на Bybit, другие биржи не подтверждают: " + xex_line, "m": m}
        if xadj:
            score += xadj
        if xtxt:
            reasons.append(xtxt)
        if xc.get("prem") is not None and abs(xc["prem"]) >= 0.5:
            reasons.append(f"Цена Bybit отличается от других бирж на {xc['prem']:+.2f}%")
    if penalty:                       # v8.1: yumshoq rejim jarimalari
        score -= penalty
        reasons.extend(pen_reasons)
        m["penalty"] = penalty
    conflict = conflicts_with_btc_regime(symbol, side, regime) and corr_w > 0
    if conflict:
        score -= C.PUMP_BTC_PENALTY * corr_w
        reasons.append("Против тренда BTC" + (f" (corr {corr:.2f})" if corr is not None else ""))
    score_i = max(0, min(100, int(round(score))))
    m["score"] = score_i
    if score_i < C.PUMP_MIN_SCORE:
        return {"alert": None, "reject": f"скор {score_i} < {C.PUMP_MIN_SCORE}", "m": m}

    # --- kuchli impuls -> TP3: yuqori ball + katta hajm + diapazon sinishi + trendga qarshi emas + OI o'sishi/noma'lum
    tp3 = rr3 = None
    strong = (C.PUMP_TP3_ENABLED and score_i >= C.PUMP_TP3_MIN_SCORE and vol_x >= C.PUMP_TP3_VOL_X
              and breakout is True and not conflict and mr >= 1.2
              and (oi_chg is None or oi_chg >= 0.0) and not (tc and tc["against"]))
    if strong:
        rr3 = float(C.PUMP_TP3_RR)
        tp3 = price + sgn * rr3 * risk
        reasons.append(f"Сильный импульс → добавлен TP3 ({rr3:g}R)")

    tfms = sim.tf_ms(EVAL_INTERVAL)
    ts = int((now_ms or time.time() * 1000) // tfms * tfms)
    alert = Alert(
        symbol=symbol, kind=kind, side=side, score=score_i, entry=price, sl=sl, tp1=tp1, tp2=tp2,
        rr1=1.0, rr2=2.0, risk_pct=risk_pct, ts=ts, ch5=ch5, ch15=ch15, vol_x=vol_x,
        peak_x=peak_x, oi_chg=oi_chg, ext=ext, retr=retr, turn24=turn24,
        btc_conflict=conflict, breakout=breakout, reasons=reasons, tp3=tp3, rr3=rr3,
        trend=(tc["trend"] if tc else None), line_broken=(tc["broken"] if tc else None),
        corr=corr, beta=beta, resid=resid, spread=spread, funding=funding, pressure=aligned_p,
        ob_share=ob, move_atr=move_atr, candles=c[-60:],
        taker=(ctx or {}).get("taker"), crowd=(ctx or {}).get("crowd"),
        liq_with=(ctx or {}).get("liq_with", 0.0) or 0.0, liq_against=(ctx or {}).get("liq_against", 0.0) or 0.0,
        xex_line=xex_line)
    return {"alert": alert, "reject": None, "m": m}


# ---------------------------------------------------------- cooldown / limit
def _recent(symbol: str, side: str, sec: int) -> bool:
    try:
        with db.tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND sent_ts>=? LIMIT 1",
                (symbol, TF, side, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception as e:
        logger.warning(f"pump cooldown tekshiruvi xatosi: {e}")
        return _MEM_SENT.get((symbol, side), 0) >= time.time() - sec


def _recent_opposite(symbol: str, side: str, sec: int) -> bool:
    """v8.2: shu coinga QARSHI yo'nalishda yaqinda signal yuborilganmi? (LONG<->SHORT flip himoyasi)"""
    if sec <= 0:
        return False
    other = "SHORT" if side == "LONG" else "LONG"
    try:
        with db.tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND sent_ts>=? LIMIT 1",
                (symbol, TF, other, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception as e:
        logger.warning(f"pump opposite lock xatosi: {e}")
        return _MEM_SENT.get((symbol, other), 0) >= time.time() - sec


def _recent_sl(symbol: str, side: str, sec: int) -> bool:
    """Shu coin+yo'nalish yaqinda SL urganmi? (qayta kirmaslik uchun uzoqroq cooldown)"""
    if sec <= 0:
        return False
    try:
        with db.tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND status='sl' "
                "AND closed_ts>=? LIMIT 1",
                (symbol, TF, side, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception as e:
        logger.warning(f"pump SL cooldown xatosi: {e}")
        return False


def _fetch_1h_closed(sym: str) -> Optional[list]:
    c = A.bybit_klines(sym, "60", 120)
    time.sleep(0.1)
    return c[:-1] if c else None            # shakllanayotgan shamni tashlaymiz


def _sent_last_hour() -> int:
    try:
        with db.tx() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM signals WHERE tf=? AND sent_ts>=?",
                (TF, int(time.time()) - 3600)).fetchone()[0])
    except Exception as e:
        logger.warning(f"pump soatlik limit xatosi: {e}")
        return 0


def _paused() -> bool:
    """Oxirgi N yopilgan pump savdosi hammasi SL bo'lsa va oxirgisi yaqinda yopilgan bo'lsa — pauza."""
    n, sec = C.PUMP_PAUSE_AFTER_SL, C.PUMP_PAUSE_SECONDS
    if n <= 0 or sec <= 0:
        return False
    try:
        with db.tx() as conn:
            rows = conn.execute(
                "SELECT status, closed_ts FROM signals WHERE tf=? AND status!='open' "
                "AND closed_ts IS NOT NULL ORDER BY closed_ts DESC LIMIT ?", (TF, n)).fetchall()
        return (len(rows) >= n and all(r[0] == "sl" for r in rows)
                and time.time() - int(rows[0][1]) < sec)
    except Exception as e:
        logger.warning(f"pump pauza tekshiruvi xatosi: {e}")
        return False


def mark_sent(a: Alert):
    _MEM_SENT[(a.symbol, a.side)] = time.time()


# ---------------------------------------------------- v6.4: 2-bosqich yordamchilari
_BTC_LOCK = threading.Lock()


def _load_btc(store: dict) -> None:
    """BTC 1m/5m shamlari — skanda BIR marta (faqat nomzod 2-bosqichga o'tsa). v7.0: parallel ishchilar
    uchun qulf — birinchisi yuklaydi, qolganlari tayyor bo'lguncha kutadi."""
    with _BTC_LOCK:
        if store.get("done"):
            return
        try:
            with ThreadPoolExecutor(max_workers=2) as ex:
                f1 = ex.submit(A.bybit_klines, "BTCUSDT", "1", 60)
                f5 = ex.submit(A.bybit_klines, "BTCUSDT", "5", 130)
                c1, c5 = f1.result(), f5.result()
            store["c1"], store["c5"] = c1, (c5[:-1] if c5 else None)
        except Exception as e:
            logger.warning(f"BTC ma'lumoti olinmadi: {e}")
        store["done"] = True


def _fetch_ob_share(sym: str, up: bool) -> Optional[float]:
    """Orderbook (25 daraja): harakat tomonidagi hajm ulushi (0..1). Olinmasa None."""
    d = A._get("https://api.bybit.com/v5/market/orderbook", {"category": "linear", "symbol": sym, "limit": 25})
    time.sleep(0.1)
    try:
        if not d or d.get("retCode") != 0:
            return None
        r = d["result"]
        bids = sum(float(x[0]) * float(x[1]) for x in r.get("b", []))
        asks = sum(float(x[0]) * float(x[1]) for x in r.get("a", []))
        if bids + asks <= 0:
            return None
        share = bids / (bids + asks)
        return share if up else 1 - share
    except Exception:
        return None


def _full_eval(sym: str, c: list, oi: Optional[float], regime: str, turn: float, res: dict, btc_store: dict) -> dict:
    """1-bosqichdan o'tgan nomzod uchun to'liq tekshiruv. v7.0: so'rovlar 2 ta PARALLEL raundda
    (1: 5m + 1h + BTC; 2: orderbook + taker + L/S) — oldin ~7 ta ketma-ket edi."""
    tk = _TK.get(sym)
    with ThreadPoolExecutor(max_workers=3) as ex:
        f5 = ex.submit(A.bybit_klines, sym, "5", 130)
        f1h = ex.submit(_fetch_1h_closed, sym) if C.PUMP_TREND_FILTER else None
        fbtc = ex.submit(_load_btc, btc_store) if C.PUMP_USE_BTC_BETA else None
        c5 = f5.result()
        c1h = (f1h.result() or []) if f1h else None      # v7.3: olib bo'lmasa [] -> yangi coin yo'li
        if fbtc:
            fbtc.result()
    btc = None
    if C.PUMP_USE_BTC_BETA and c5:
        btc = btc_context(btc_store.get("c1"), btc_store.get("c5"), c5[:-1])
    res = evaluate(sym, c, oi, regime, turn, c5=c5, c1h=c1h, btc=btc, tk=tk)
    a = res["alert"]
    if a:
        up = a.kind == "PUMP"
        share, ctx = None, None
        with ThreadPoolExecutor(max_workers=2) as ex:
            fob = ex.submit(_fetch_ob_share, sym, up) if C.PUMP_USE_ORDERBOOK else None
            fctx = None
            if C.PUMP_USE_CTX or C.PUMP_USE_LIQ:
                from engine import market_ctx
                fctx = ex.submit(market_ctx.pump_ctx, sym, up)   # ichida taker + L/S ham parallel
            share = fob.result() if fob else None
            ctx = fctx.result() if fctx else None
        xc = None
        if C.XEX_ENABLED:
            try:
                from engine import xex
                xc = xex.confirm_move(sym, up, a.ch5, a.ch15, bybit_px=a.entry)
            except Exception as e:
                logger.debug(f"Pump {sym}: xex xatosi: {e}")
        if share is not None or ctx or xc:
            res = evaluate(sym, c, oi, regime, turn, c5=c5, c1h=c1h, btc=btc, tk=tk, ob=share, ctx=ctx, xc=xc)
    return res


# ------------------------------------------------- OI o'syapti, narx tinch (v6.9)
_PRE_SENT: Dict[str, float] = {}          # sym -> oxirgi ogohlantirish vaqti
_PRE_TIMES: Deque[float] = deque()        # soatlik limit uchun
PRE_QUEUE: List[dict] = []                # scan() to'ldiradi, _run() yuboradi
_PRE_CTX: Dict[str, dict] = {}            # sym -> oxirgi accumulation (signalga qator qo'shish uchun)


def pre_note(symbol: str, side: Optional[str] = None, now: Optional[float] = None) -> str:
    """Shu coin uchun yaqinda accumulation bo'lgan bo'lsa — signalga qo'shiladigan qator, aks holda ''."""
    d = _PRE_CTX.get(symbol)
    now = now or time.time()
    if not d or now - d["ts"] > C.PUMP_PRE_NOTE_TTL_SEC:
        return ""
    mins = max(1, int((now - d["ts"]) / 60))
    arrow = {"up": "⬆️", "down": "⬇️", "none": ""}[d["bias"]]
    mark = ""
    if side and d["bias"] != "none":
        agree = (d["bias"] == "up") == (side.upper() == "LONG")
        mark = " ✅ совпадает" if agree else " ⚠️ против"
    return f"⏳ Накопление {mins} мин назад: OI {d['oi']:+.1f}% при тихой цене {arrow}{mark}".strip()


def pre_scan(now: float, uni: List[Tuple[str, float, float]], exclude: set) -> List[dict]:
    """Impuls OLDIDAN ogohlantirish: ~15 daqiqada OI sezilarli o'sdi, narx esa deyarli turgan
    (pozitsiyalar yig'ilyapti). Bu signal EMAS — SL/TP yo'q, statistikaga yozilmaydi."""
    if not C.PUMP_PRE:
        return []
    while _PRE_TIMES and _PRE_TIMES[0] < now - 3600:
        _PRE_TIMES.popleft()
    room = C.PUMP_PRE_MAX_PER_HOUR - len(_PRE_TIMES)
    if room <= 0:
        return []
    found = []
    for sym, price, turn in uni:
        if sym in exclude or now - _PRE_SENT.get(sym, 0.0) < C.PUMP_PRE_COOLDOWN_SEC:
            continue
        with _DATA_LOCK:
            h = _HIST.get(sym)
            hl = h[-1] if h else None
        if not hl or hl[2] < C.PUMP_PRE_MIN_OI_USD:
            continue
        old = _at(sym, 900, now, 150)
        if not old or old[1] <= 0 or old[2] <= 0:
            continue
        oi_ch = (hl[2] / old[2] - 1) * 100
        px_ch = (price / old[1] - 1) * 100
        if oi_ch >= C.PUMP_PRE_OI_PCT and abs(px_ch) <= C.PUMP_PRE_PRICE_PCT:
            found.append((oi_ch, sym, px_ch, turn))
    found.sort(reverse=True)
    out: List[dict] = []
    from engine import market_ctx
    for oi_ch, sym, px_ch, turn in found[:min(2, room)]:
        taker = market_ctx.taker_share(sym)
        ls = market_ctx.long_share(sym)
        tk = _TK.get(sym) or {}
        fund = tk.get("funding")
        vote = 0
        if taker is not None:
            vote += 1 if taker >= 0.58 else (-1 if taker <= 0.42 else 0)
        if ls is not None:                         # olomon bir tomonda — teskari tomonga siqish yoqilg'isi
            vote += 1 if ls <= 0.42 else (-1 if ls >= 0.62 else 0)
        if fund is not None:
            vote += 1 if fund <= -0.05 else (-1 if fund >= 0.05 else 0)
        bias = "up" if vote >= 1 else ("down" if vote <= -1 else "none")
        _PRE_SENT[sym] = now
        _PRE_TIMES.append(now)
        d = {"symbol": sym, "oi": oi_ch, "px": px_ch, "taker": taker, "ls": ls,
             "funding": fund, "bias": bias, "turn": turn, "ts": now}
        _PRE_CTX[sym] = d
        out.append(d)
    for k in [k for k, v in _PRE_CTX.items() if now - v["ts"] > 4 * 3600]:   # xotira tozalash
        _PRE_CTX.pop(k, None)
    return out


def format_pre(d: dict) -> str:
    bias = {"up": "⬆️ вверх", "down": "⬇️ вниз", "none": "неясно"}[d["bias"]]
    bits = []
    if d.get("taker") is not None:
        bits.append(f"тейкеры {d['taker'] * 100:.0f}% покупают")
    if d.get("ls") is not None:
        bits.append(f"аккаунтов в лонгах {d['ls'] * 100:.0f}%")
    if d.get("funding") is not None:
        bits.append(f"funding {d['funding']:+.3f}%")
    lines = [
        f"⏳ <b>НАКОПЛЕНИЕ · {d['symbol']}</b>",
        f"OI {d['oi']:+.1f}% за 15м · цена {d['px']:+.1f}% (тихо)",
        f"🧭 Уклон: <b>{bias}</b>" + (f" · {' · '.join(bits)}" if bits else ""),
        "⚠️ Предупреждение, не сигнал входа: движение возможно, но направление не гарантировано.",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------- skan
def scan() -> List[Alert]:
    """Bitta skan: tickers -> nomzodlar -> 1m tahlil. Yuboriladigan Alert'lar (ball bo'yicha)."""
    now = time.time()
    STATE["scans"] += 1
    STATE["first_ts"] = STATE["first_ts"] or now
    STATE["last_ts"] = now
    items = fetch_tickers()
    if items is None:
        STATE["last_error"] = "Bybit tickers olinmadi"
        logger.warning("Pump: Bybit tickers olinmadi")
        return []
    STATE["last_error"] = ""
    uni = _update_history(items, now)
    cands = _prefilter(now, uni)
    STATE["universe"], STATE["candidates"] = len(uni), len(cands)
    try:
        PRE_QUEUE.extend(pre_scan(now, uni, {x[1] for x in cands}))
    except Exception as e:
        logger.warning(f"Pre-scan xatosi: {e}")
    if not cands:
        return []

    room = C.PUMP_MAX_ALERTS_PER_HOUR - _sent_last_hour()
    if room <= 0:
        logger.info("Pump: soatlik limitga yetildi")
        return []

    regime = "neutral"
    if C.USE_BTC_FILTER:
        try:
            regime = get_btc_regime()
        except Exception:
            regime = "neutral"

    out: List[Alert] = []
    btc_store: dict = {}
    def one(item):
        _, sym, turn = item
        try:
            c = A.bybit_klines(sym, "1", win_len())
            if not c:
                return sym, None
            oi = _oi_change(sym, now)
            res = evaluate(sym, c, oi, regime, turn, tk=_TK.get(sym))
            if res["alert"]:                          # 2-bosqich: 5m + 1h trend + BTC beta + orderbook + taker/LS
                res = _full_eval(sym, c, oi, regime, turn, res, btc_store)
            return sym, res
        except Exception as e:
            logger.warning(f"Pump {sym}: tekshiruv xatosi: {e}")
            return sym, None

    with ThreadPoolExecutor(max_workers=max(1, C.PUMP_WORKERS)) as ex:
        results = list(ex.map(one, cands))
    for sym, res in results:                          # cooldown/DB tekshiruvlari — ketma-ket
        if not res:
            continue
        a = res["alert"]
        if not a:
            logger.debug(f"Pump {sym}: {res['reject']}")
            continue
        if _recent(sym, a.side, C.PUMP_COOLDOWN_SECONDS):
            continue
        if a.score < C.PUMP_OPP_MIN_SCORE and _recent_opposite(sym, a.side, C.PUMP_OPP_LOCK_SECONDS):
            logger.info(f"Pump {sym}: qarama-qarshi signal blokda (ball {a.score} < {C.PUMP_OPP_MIN_SCORE})")
            continue
        if _recent_sl(sym, a.side, C.PUMP_SL_COOLDOWN_SECONDS):
            logger.info(f"Pump {sym}: yaqinda SL urgan, qayta kirilmaydi")
            continue
        out.append(a)
    STATE["last_dur"] = round(time.time() - now, 1)
    out.sort(key=lambda x: -x.score)
    out = out[:min(C.PUMP_MAX_ALERTS_PER_SCAN, room)]
    STATE["alerts"] += len(out)
    return out


def check(symbol: str) -> Optional[dict]:
    """/pd_check: bitta coin uchun hozirgi holat (nomzod filtrisiz) va rad etish sababi."""
    c = A.bybit_klines(symbol, "1", win_len())
    if not c:
        return None
    now = time.time()
    regime = "neutral"
    if C.USE_BTC_FILTER:
        try:
            regime = get_btc_regime()
        except Exception:
            pass
    oi = _oi_change(symbol, now)
    with _DATA_LOCK:
        tk = dict(_TK.get(symbol) or {}) or None
    turn = (tk or {}).get("turn", 0.0)
    res = evaluate(symbol, c, oi, regime, turn, tk=tk)
    if res["alert"]:
        res = _full_eval(symbol, c, oi, regime, turn, res, {})
    return res


# ------------------------------------------------------------------- matn
def _pct(a: Alert, v: float) -> str:
    return f"{(v - a.entry) / a.entry * 100:+.2f}%"


def grade_of(score: int):
    """(harf, rang) — signal sifati bahosi."""
    if score >= 85:
        return "A+", "#2ecc71"
    if score >= 75:
        return "A", "#2ecc71"
    if score >= 65:
        return "B", "#f5b942"
    if score >= 55:
        return "C", "#f08a4b"
    return "D", "#e5484d"


def format_alert(a: Alert) -> str:
    """Ixcham pump/dump kartasi (Telegram HTML)."""
    from engine.tg import p
    from engine.trail import bar
    up = a.kind == "PUMP"
    head = "🚀 PUMP" if up else "🩸 DUMP"
    fire = " 🔥" if a.score >= 80 else ""
    grade, _ = grade_of(a.score)
    hours = C.PUMP_EXPIRE_CANDLES * 5 / 60
    risk = abs(a.entry - a.sl)
    long_ = a.side == "LONG"
    limit_px = a.entry + (0.5 * risk if long_ else -0.5 * risk)

    mv = f"📊 {a.ch5:+.1f}%/5м · {a.ch15:+.1f}%/15м · объём ×{a.vol_x:.1f}"
    bits = []
    if a.oi_chg is not None:
        bits.append(f"OI {a.oi_chg:+.1f}%")
    if a.ob_share is not None:
        bits.append(f"стакан {a.ob_share * 100:.0f}% за")
    if a.funding is not None and abs(a.funding) >= 0.05:
        bits.append(f"funding {a.funding:+.2f}%")
    if a.taker is not None:
        bits.append(f"тейкеры {a.taker * 100:.0f}%")
    if a.crowd is not None:
        bits.append(f"L/S {a.crowd * 100:.0f}% за")
    if a.liq_with >= C.PUMP_LIQ_MIN_USD:
        bits.append(f"ликв. ${a.liq_with / 1000:.0f}k")
    ctx = []
    if a.breakout:
        ctx.append(f"пробой {C.PUMP_BREAKOUT_HOURS}ч")
    tr = {"up": "↑", "down": "↓", "flat": "→"}.get(a.trend or "")
    if tr:
        ctx.append(f"тренд 1ч {tr}")
    if a.corr is not None and a.resid is not None:
        ctx.append(f"BTC-независимо {a.resid:+.1f}%")
    if a.btc_conflict:
        ctx.append("⚠️ против BTC")

    lines = [
        f"{head} · <b>{a.symbol}</b>{fire}",
        f"{bar(a.score)} <b>{grade}</b> · {a.score}/100 · <b>{a.side}</b>",
        "",
        f"🎯 Вход <code>{p(a.entry)}</code>",
        f"🛑 SL <code>{p(a.sl)}</code> ({_pct(a, a.sl)})",
        f"✅ TP1 <code>{p(a.tp1)}</code> ({_pct(a, a.tp1)}) · TP2 <code>{p(a.tp2)}</code> ({_pct(a, a.tp2)})",
    ]
    if a.tp3:
        lines.append(f"🏆 TP3 <code>{p(a.tp3)}</code> ({_pct(a, a.tp3)}) · закрытие 40/30/30")
    lines += ["", mv]
    if bits:
        lines.append("🧭 " + " · ".join(bits))
    if ctx:
        lines.append("🧱 " + " · ".join(ctx))
    if getattr(a, "xex_line", ""):
        lines.append("🌐 " + a.xex_line)
    note = pre_note(a.symbol, a.side)
    if note:
        lines.append(note)
    chase = "выше" if long_ else "ниже"
    lines.append(f"⏱ ~{hours:.0f} ч · не догонять {chase} <code>{p(limit_px)}</code>")
    lines.append("💡 Подсказки по SL/TP придут ответом на это сообщение")
    return "\n".join(lines)


def format_check(symbol: str, res: dict) -> str:
    m, a = res["m"], res["alert"]
    lines = [f"🔎 {symbol} — детектор pump/dump (1m)\n"]
    if "ch5" in m:
        lines.append(f"Движение: {m['ch5']:+.2f}% / 5м, {m['ch15']:+.2f}% / 15м "
                     f"(порог {m.get('t5', C.PUMP_MOVE_5M_PCT):.2g}% / {m.get('t15', C.PUMP_MOVE_15M_PCT):.2g}%)")
    if "vol_x" in m:
        lines.append(f"Объём: x{m['vol_x']:.1f} (нужно x{C.PUMP_VOL_X:g}), пик x{m['peak_x']:.1f}")
    if "ext" in m:
        lines.append(f"Ушла за 30 мин: {m['ext']:.1f}% (макс. {C.PUMP_MAX_EXT_PCT:g}%)")
    if "retr" in m:
        lines.append(f"Откат от экстремума: {m['retr'] * 100:.0f}% (макс. {MAX_RETRACE * 100:.0f}%)")
    if m.get("breakout") is not None:
        lines.append("Пробой диапазона: " + ("да ✅" if m["breakout"] else "нет ❌"))
    if "pullback" in m:
        lines.append(f"Откат внутри импульса: {m['pullback'] * 100:.0f}% (нужно от {C.PUMP_MIN_PULLBACK * 100:.0f}%)")
    if "cost_r" in m:
        lines.append(f"Риск {m['risk_pct']:.1f}% · издержки {m['cost_r']:.2f}R (макс. {C.PUMP_MAX_COST_R:.2f}R)")
    if m.get("trend"):
        lines.append(f"Тренд 1ч: {m['trend']}" + (", линия пробита ✅" if m.get("line_broken") else ""))
    if "move_atr" in m:
        lines.append(f"Движение в ATR: {m['move_atr']:.1f}× (нужно от {C.PUMP_MIN_ATR_MULT:g}×)")
    if "spread" in m:
        lines.append(f"Спред: {m['spread']:.2f}% (макс. {C.PUMP_MAX_SPREAD_PCT:g}%)")
    if "pressure" in m:
        lines.append(f"Давление: {m['pressure']:+.2f} (нужно от {C.PUMP_MIN_PRESSURE:g})")
    if "corr" in m:
        lines.append(f"BTC: corr {m['corr']:.2f}, β {m['beta']:.2f}" +
                     (f", своё движение {m['resid']:+.1f}%" if m.get("resid") is not None else ", BTC-фильтр не применяется (низкая корреляция)"))
    if m.get("funding") is not None:
        lines.append(f"Funding: {m['funding']:+.3f}%")
    if m.get("ob_share") is not None:
        lines.append(f"Стакан за движение: {m['ob_share'] * 100:.0f}%")
    if "score" in m:
        lines.append(f"Скор: {m['score']}/100 (порог {C.PUMP_MIN_SCORE})")
    lines.append("")
    if a:
        lines.append(f"✅ Условия выполнены: {a.kind} ({a.side}). Сигнал отправился бы, если нет cooldown.")
    else:
        lines.append(f"❌ Не проходит: {res['reject']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ backtest
def _aggregate_5m(c1: list) -> list:
    """1m -> 5m (faqat to'liq 5 ta shamdan iborat bucketlar)."""
    out, cur, key = [], [], None
    for x in c1:
        k = x[0] // 300000
        if k != key:
            if len(cur) == 5:
                out.append((cur[0][0] // 300000 * 300000, cur[0][1], max(y[2] for y in cur),
                            min(y[3] for y in cur), cur[-1][4], sum(y[5] for y in cur)))
            cur, key = [], k
        cur.append(x)
    if len(cur) == 5:
        out.append((cur[0][0] // 300000 * 300000, cur[0][1], max(y[2] for y in cur),
                    min(y[3] for y in cur), cur[-1][4], sum(y[5] for y in cur)))
    return out


def backtest(symbol: str, bars: Optional[int] = None, btc_hist: Optional[list] = None) -> Optional[dict]:
    """Detektorni tarixiy 1m ma'lumotda sinaydi (jonli bilan bir xil evaluate()).
    Kirish = signal shamining yopilish narxi; SL/TP 1m shamlar bilan (bir shamda ikkalasi
    urilsa SL hisoblanadi); xarajatlar R da ayriladi. OI va BTC rejimi tarixda yo'q — hisobga olinmaydi."""
    bars = bars or C.PUMP_BACKTEST_BARS
    c1 = A.bybit_klines_history(symbol, "1", bars)
    if len(c1) < 400:
        return None
    b5 = _aggregate_5m(c1)
    h1: list = []
    if C.PUMP_TREND_FILTER:                    # 1h tarix: signal paytida faqat YOPILGAN 1h shamlar (kelajakka qarash yo'q)
        h1 = A.bybit_klines_history(symbol, "60", len(c1) // 60 + 130)
    bt1_ts: list = []
    bt5: list = []
    bt5_ts: list = []
    if btc_hist and C.PUMP_USE_BTC_BETA and symbol != "BTCUSDT":      # v6.4: BTC beta tarixda ham ishlaydi
        bt1_ts = [x[0] for x in btc_hist]
        bt5 = _aggregate_5m(btc_hist)
        bt5_ts = [x[0] for x in bt5]
    exp = C.PUMP_EXPIRE_CANDLES * 5            # 1m shamlarda
    cool = max(1, C.PUMP_COOLDOWN_SECONDS // 60)
    trades: List[dict] = []
    W = win_len()
    k, i, kh = 0, W - 1, 0
    while i < len(c1) - 1:
        w = c1[i - (W - 1):i + 1]
        res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0])
        if res["alert"]:
            while k < len(b5) and b5[k][0] + 300000 <= w[-1][0] + 60000:
                k += 1
            while kh < len(h1) and h1[kh][0] + 3600000 <= w[-1][0] + 60000:
                kh += 1
            btc = None
            if bt1_ts:
                j1 = bisect.bisect_right(bt1_ts, w[-1][0])
                j5 = bisect.bisect_right(bt5_ts, w[-1][0] - 300000 + 60000 - 1)   # faqat yopilgan 5m
                btc = btc_context(btc_hist[max(0, j1 - 60):j1], bt5[max(0, j5 - 130):j5],
                                  b5[max(0, k - 130):k])
            res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0],
                           c5=b5[max(0, k - 130):k], c1h=(h1[max(0, kh - 120):kh] if h1 else None), btc=btc)
        a = res["alert"]
        if not a:
            i += 1
            continue
        end = min(len(c1), i + 1 + exp)
        hit1, status, gross = False, None, None
        for j in range(i + 1, end):
            if a.tp3:
                hit1, status, gross = sim.step3(a.side, a.entry, a.sl, a.tp1, a.tp2, a.tp3, 1.0, 2.0,
                                                a.rr3, int(hit1), c1[j][2], c1[j][3])
            else:
                hit1, status, gross = sim.step(a.side, a.entry, a.sl, a.tp1, a.tp2, 1.0, 2.0,
                                               hit1, c1[j][2], c1[j][3])
            if status:
                break
        if not status:
            if end - i - 1 < exp:              # ma'lumot tugadi — natija noma'lum
                break
            status = "expired"
            gross = (sim.expire_gross3(a.side, a.entry, a.sl, 1.0, 2.0, int(hit1), c1[end - 1][4]) if a.tp3
                     else sim.expire_gross(a.side, a.entry, a.sl, 1.0, hit1, c1[end - 1][4]))
        cost = sim.cost_r(a.entry, a.sl, C.FEE_PCT, C.SLIPPAGE_PCT)
        trades.append({"side": a.side, "score": a.score, "status": status, "tp3": bool(a.tp3),
                       "gross": gross, "net": gross - cost, "cost": cost})
        i += cool                               # cooldown
    return {"symbol": symbol, "bars": len(c1), "trades": trades}


def why(symbol: str, bars: Optional[int] = None) -> Optional[dict]:
    """/pd_why: oxirgi ~2 kunlik 1m tarixda detektor NEGA signal bermaganini sanaydi.
    Faqat harakat chegaradan o'tgan daqiqalar hisobga olinadi; har sabab uchun son va birinchi misol.
    Backtest bilan bir xil evaluate() (OI/stakan/funding tarixda yo'q)."""
    import re
    bars = bars or C.PUMP_BACKTEST_BARS
    c1 = A.bybit_klines_history(symbol, "1", bars)
    if len(c1) < 400:
        return None
    b5 = _aggregate_5m(c1)
    h1: list = A.bybit_klines_history(symbol, "60", len(c1) // 60 + 130) if C.PUMP_TREND_FILTER else []
    stats: Dict[str, dict] = {}
    starts: Dict[str, dict] = {}          # v7.3: harakat BOSHLANGAN dastlabki daqiqalar (kech kirish emas, ERTA kirish muhim)
    passed, moving, episodes = 0, 0, 0
    quiet, ep_age = 99, 99
    top = {"ch": 0.0, "ts": 0}
    k = kh = 0
    W = win_len()
    for i in range(W - 1, len(c1) - 1):
        w = c1[i - (W - 1):i + 1]
        res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0])
        if res["alert"]:
            while k < len(b5) and b5[k][0] + 300000 <= w[-1][0] + 60000:
                k += 1
            while kh < len(h1) and h1[kh][0] + 3600000 <= w[-1][0] + 60000:
                kh += 1
            res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0],
                           c5=b5[max(0, k - 130):k], c1h=(h1[max(0, kh - 120):kh] if h1 else None))
        m = res.get("m") or {}
        if "ch5" in m and max(abs(m["ch5"]), abs(m.get("ch15", 0))) > top["ch"]:
            top = {"ch": max(abs(m["ch5"]), abs(m.get("ch15", 0))), "ts": w[-1][0]}
        if res["alert"]:
            if quiet >= 15:
                episodes += 1
                ep_age = 0
            quiet = 0
            ep_age += 1
            moving += 1
            passed += 1
            continue
        reason = res["reject"] or "?"
        if reason.startswith("движение ниже порога") or reason.startswith("недостаточно истории"):
            quiet += 1
            continue
        if quiet >= 15:                     # 15+ tinch daqiqadan keyin harakat boshlandi = yangi epizod
            episodes += 1
            ep_age = 0
        quiet = 0
        moving += 1
        key = re.sub(r"[-+]?\d+(?:[.,]\d+)?", "#", reason)
        d = stats.setdefault(key, {"n": 0, "ts": w[-1][0], "ex": reason})
        d["n"] += 1
        if ep_age < 8:                      # epizodning dastlabki 8 daqiqasi
            ds = starts.setdefault(key, {"n": 0, "ts": w[-1][0], "ex": reason})
            ds["n"] += 1
        ep_age += 1
    return {"symbol": symbol, "bars": len(c1), "moving": moving, "passed": passed,
            "stats": sorted(stats.values(), key=lambda x: -x["n"]), "top": top,
            "episodes": episodes, "starts": sorted(starts.values(), key=lambda x: -x["n"])}


def format_why(r: dict) -> str:
    off = C.STATS_TZ_OFFSET * 3600

    def hm(ms):
        return time.strftime("%d.%m %H:%M", time.gmtime(ms / 1000 + off))
    lines = [f"🔬 {r['symbol']}: почему не было сигнала (~{r['bars'] / 1440:.1f} дн., 1m)", ""]
    if r["top"]["ts"]:
        lines.append(f"Макс. движение за 5м/15м: {r['top']['ch']:.1f}% (около {hm(r['top']['ts'])})")
    lines.append(f"Минут с движением выше порога: {r['moving']} · из них прошли все фильтры: {r['passed']}")
    if not r["stats"]:
        lines.append("\nОтказов по фильтрам нет — движение ни разу не превысило порог.")
        return "\n".join(lines)
    if r.get("starts"):
        lines.append(f"\nВ НАЧАЛЕ движения (первые 8 мин, эпизодов: {r.get('episodes', 0)}) — что блокировало вход:")
        for d in r["starts"][:5]:
            lines.append(f"• ×{d['n']} — {d['ex']}\n   ({hm(d['ts'])})")
    lines.append("\nГлавные причины отказа за всё время (минут · первый пример):")
    for d in r["stats"][:6]:
        lines.append(f"• ×{d['n']} — {d['ex']}\n   ({hm(d['ts'])})")
    lines.append("\nНастройки: /params → «Pump/Dump: фильтры». Каждый фильтр можно ослабить.")
    return "\n".join(lines)[:3800]


def backtest_many(symbols: List[str]) -> Optional[dict]:
    allt, per, ok = [], [], 0
    bars = 0
    btc_hist = None
    if C.PUMP_USE_BTC_BETA:
        try:
            btc_hist = A.bybit_klines_history("BTCUSDT", "1", C.PUMP_BACKTEST_BARS) or None
        except Exception as e:
            logger.warning(f"Backtest: BTC tarixi olinmadi: {e}")
    for sym in symbols:
        r = backtest(sym, btc_hist=btc_hist)
        if not r:
            continue
        ok += 1
        bars += r["bars"]
        allt.extend(r["trades"])
        per.append((sym, len(r["trades"]), sum(t["net"] for t in r["trades"])))
    if not ok:
        return None
    return summarize(allt, per, ok, bars)


def summarize(trades: List[dict], per: list, ok: int, bars: int) -> dict:
    n = len(trades)
    nets = [t["net"] for t in trades]
    gains, losses = sum(x for x in nets if x > 0), -sum(x for x in nets if x < 0)
    by_status: Dict[str, int] = {}
    for t in trades:
        by_status[t["status"]] = by_status.get(t["status"], 0) + 1
    return {
        "symbols_ok": ok, "bars": bars, "trades": n,
        "wins": sum(1 for x in nets if x > 0),
        "winrate": round(sum(1 for x in nets if x > 0) / n * 100, 1) if n else 0,
        "total_R": round(sum(nets), 2),
        "gross_R": round(sum(t["gross"] for t in trades), 2),
        "cost_R": round(sum(t["cost"] for t in trades), 2),
        "avg_R": round(sum(nets) / n, 2) if n else 0,
        "pf": round(gains / losses, 2) if losses > 0 else None,
        "by_status": by_status, "strong": sum(1 for t in trades if t.get("tp3")),
        "per_symbol": sorted(per, key=lambda x: -x[2]),
        "profitable_symbols": sum(1 for _, nn, r in per if nn and r > 0),
        "active_symbols": sum(1 for _, nn, _ in per if nn),
    }


def format_backtest(r: dict) -> str:
    days = r["bars"] / max(r["symbols_ok"], 1) / 60 / 24
    n = r["trades"]
    pf = r["pf"] if r["pf"] is not None else "—"
    bs = r["by_status"]
    lines = [
        f"🧪 Pump/Dump бэктест, ~{days:.1f} дн., токенов: {r['symbols_ok']}", "",
        f"Сделок: {n}",
        f"Прибыльных: {r['wins']} ({r['winrate']}%)",
        f"Итого (после издержек): {r['total_R']:+.2f}R",
        f"До издержек: {r['gross_R']:+.2f}R | издержки: -{r['cost_R']:.2f}R",
        f"Среднее: {r['avg_R']:+.2f}R | Profit factor: {pf}",
        f"TP3: {bs.get('tp3', 0)} | TP2: {bs.get('tp2', 0)} | TP1+TP2: {bs.get('lock', 0)} | "
        f"TP1+BE: {bs.get('be', 0)} | SL: {bs.get('sl', 0)} | по сроку: {bs.get('expired', 0)}",
        f"Сильных (с TP3): {r.get('strong', 0)}",
    ]
    if r["active_symbols"]:
        lines.append(f"Токенов в плюсе: {r['profitable_symbols']}/{r['active_symbols']}")
        top = r["per_symbol"]
        lines.append("Лучшие: " + ", ".join(f"{s} {t:+.1f}R" for s, nn, t in top[:3] if nn))
        lines.append("Худшие: " + ", ".join(f"{s} {t:+.1f}R" for s, nn, t in top[-3:][::-1] if nn))
    if n < 30:
        lines.append("\n⚠️ Меньше 30 сделок — статистически ненадёжно. Увеличьте PUMP_BACKTEST_BARS "
                     "или проверьте больше токенов.")
    lines.append("\nℹ️ В бэктесте участвуют: BTC corr/β/residual, ATR, давление, тени. "
                 "Недоступны в истории: OI, funding, спред, стакан, 6ч-режим BTC "
                 "(в боте они дополнительно фильтруют).")
    return "\n".join(lines)


# =================================================================== Telegram
import asyncio  # noqa: E402

from config import ADMIN_CHAT_IDS  # noqa: E402
from engine import tg  # noqa: E402
from engine.evaluator import evaluate_pending, get_stats, record_signal  # noqa: E402

_lock = asyncio.Lock()


def _is_admin(update) -> bool:
    user = update.effective_user
    return user is not None and user.id in ADMIN_CHAT_IDS


async def _run(bot) -> int:
    """Bitta skan + yuborish. Yuborilgan alertlar soni."""
    async with _lock:
        alerts = await asyncio.to_thread(scan)
        if alerts and await asyncio.to_thread(_paused):
            logger.info(f"Pump signallari pauzada (ketma-ket {C.PUMP_PAUSE_AFTER_SL} SL): "
                        f"{len(alerts)} ta alert tashlandi")
            alerts = []
        sent = 0
        for a in alerts:
            a.sent_ts = int(time.time())          # yuborishdan OLDIN belgilanadi; bazaga esa yuborilgach yoziladi
            buf = None
            if C.PUMP_SEND_CHART:             # grafik xatosi xabarni to'xtatmaydi
                try:
                    from engine.pump_chart import generate_pump_chart
                    buf = await asyncio.to_thread(generate_pump_chart, a)
                except Exception as e:
                    logger.warning(f"Pump grafigi chizilmadi ({a.symbol}): {e}")
            a.candles = []                    # xotirani bo'shatish
            delivered = await tg.broadcast(bot, ADMIN_CHAT_IDS, format_alert(a), buf, parse_mode="HTML",
                                           reply_markup=tg.live_markup(a.symbol, a.sent_ts),
                                           track=(a.symbol, TF, a.sent_ts))
            buf = None
            if not delivered:                 # Telegram xatosi: DB'ga yozmaymiz, cooldown boshlanmaydi
                logger.warning(f"Pump alert yuborilmadi ({a.symbol}) — bazaga yozilmadi, keyingi skanda qayta uriniladi")
                continue
            try:
                await asyncio.to_thread(record_signal, a, a.sent_ts)
            except Exception as e:
                logger.error(f"Pump signalni yozishda xato ({a.symbol}): {e}")
            mark_sent(a)
            from engine import features
            await asyncio.to_thread(features.record, a)       # v7.0: aniqlikni o'lchash uchun
            sent += 1
            logger.info(f"Pump alert: {a.symbol} {a.kind} skor={a.score} "
                        f"5m={a.ch5:+.1f}% x{a.vol_x:.1f}")
        pre, PRE_QUEUE[:] = list(PRE_QUEUE), []
        for d in pre:                         # v6.9: "OI o'syapti, narx tinch" ogohlantirishlari
            if not C.PUMP_PRE_STANDALONE or d["bias"] == "none":
                logger.info(f"Pre-alert (alohida yuborilmadi, signalga qo'shiladi): {d['symbol']} "
                            f"OI {d['oi']:+.1f}% uklon={d['bias']}")
                continue
            try:
                await tg.broadcast(bot, ADMIN_CHAT_IDS, format_pre(d), None, parse_mode="HTML")
                logger.info(f"Pre-alert: {d['symbol']} OI {d['oi']:+.1f}% narx {d['px']:+.1f}% uklon={d['bias']}")
            except Exception as e:
                logger.warning(f"Pre-alert yuborilmadi ({d.get('symbol')}): {e}")
        if sent:
            gc.collect()                      # grafik ishlatgan xotirani qaytarish (Render bepul tarifi)
        return sent


async def _job_scan(context):
    if not C.USE_PUMP_DETECTOR or _lock.locked():
        return
    try:
        await _run(context.bot)
    except Exception as e:
        STATE["last_error"] = str(e)[:120]
        logger.error(f"Pump skanerlashda xato: {e}")


def _progress_text(ev: dict) -> str:
    return tg.progress_text(ev, "pump")


async def _job_eval(context):
    events: list = []   # (o'chiq bo'lsa ham ochiq signallar kuzatuvi davom etadi)
    try:
        closed = await asyncio.to_thread(
            evaluate_pending, A.bybit_klines, TF, EVAL_INTERVAL, C.PUMP_EXPIRE_CANDLES, events,
            C.PUMP_STALE_CANDLES, C.PUMP_STALE_MIN_MFE_R)
    except Exception as e:
        logger.error(f"Pump baholashda xato: {e}")
        return
    for ev in events:                 # oraliq bosqichlar: ko'rsatma ASL signalga reply bo'lib boradi
        await tg.notify(context.bot, ADMIN_CHAT_IDS, _progress_text(ev),
                        ev["symbol"], ev.get("tf", TF), ev.get("sent_ts"))
    for r in closed:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, tg.result_text(r, "pump"),
                        r["symbol"], r.get("tf", TF), r.get("sent_ts"), unpin=True)
    # v6.8: ochiq signallarda impuls kuchi — SL/TP surish maslahati (asl signalga reply)
    try:
        from engine import trail
        tips = await asyncio.to_thread(trail.check_open, A.bybit_klines, TF, EVAL_INTERVAL)
    except Exception as e:
        logger.warning(f"Trail xatosi: {e}")
        tips = []
    for t in tips:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, t["text"], t["symbol"], t["tf"], t["sent_ts"],
                        parse_mode="HTML")


async def cmd_pd_scan(update, context):
    if not _is_admin(update):
        return
    if _lock.locked():
        await update.message.reply_text("⏳ Скан уже идёт, подождите.")
        return
    warm = (time.time() - STATE["first_ts"]) / 60 if STATE["first_ts"] else 0
    await update.message.reply_text("🔍 Проверяю резкие движения (pump/dump)...")
    try:
        sent = await _run(context.bot)
    except Exception as e:
        logger.error(f"Pump /pd_scan xatosi: {e}")
        await update.message.reply_text("❌ Ошибка при сканировании. Проверьте логи.")
        return
    text = (f"📊 Pump/Dump скан: монет в наблюдении {STATE['universe']}, "
            f"кандидатов {STATE['candidates']}, отправлено {sent}.")
    if warm < 5:
        text += ("\n⏳ История цен ещё копится (нужно ~5 мин после запуска; для порога 15м — ~15 мин), "
                 "поэтому часть движений пока не видна.")
    if STATE["last_error"]:
        text += f"\n⚠️ {STATE['last_error']}"
    await update.message.reply_text(text)


async def cmd_pd_check(update, context):
    if not _is_admin(update):
        return
    if not context.args:
        await update.message.reply_text("Пример: /pd_check PEPEUSDT")
        return
    symbol = context.args[0].upper()
    res = await asyncio.to_thread(check, symbol)
    if not res:
        await update.message.reply_text("❌ Не удалось получить данные (проверьте символ).")
        return
    await update.message.reply_text(format_check(symbol, res))


async def cmd_pd_stats(update, context):
    if not _is_admin(update):
        return
    st = await asyncio.to_thread(get_stats, TF)
    bs = st["by_status"]
    pf = st["profit_factor"] if st["profit_factor"] is not None else "—"
    text = (
        "📈 Статистика pump/dump (после издержек):\n\n"
        f"Закрытых: {st['total_closed']}\n"
        f"Прибыльных: {st['wins']} ({st['winrate_pct']}%)\n"
        f"Итого: {st['total_r']:+.2f}R (до издержек {st['gross_total_r']:+.2f}R)\n"
        f"Среднее: {st['avg_r']:+.2f}R | Profit factor: {pf}\n"
        f"Открытых: {st['pending']}\n\n"
        f"TP3: {bs.get('tp3', 0)} | TP2: {bs.get('tp2', 0)} | TP1+TP2: {bs.get('lock', 0)} | "
        f"TP1+BE: {bs.get('be', 0)} | SL: {bs.get('sl', 0)} | Истёк срок: {bs.get('expired', 0)}"
        + (f" | Затух: {bs.get('stale', 0)}" if bs.get('stale') else "")
        + "\n\nПодробно: /pd_detail"
    )
    if st["total_closed"] < 30:
        text += "\n\n⚠️ Меньше 30 сделок — выводы делать рано."
    await update.message.reply_text(text)


async def cmd_pd_detail(update, context):
    if not _is_admin(update):
        return
    from engine.evaluator import breakdown_text
    text = await asyncio.to_thread(breakdown_text, TF)
    await update.message.reply_text(text)


_bt_lock = asyncio.Lock()


async def cmd_pd_backtest(update, context):
    if not _is_admin(update):
        return
    if _bt_lock.locked():
        await update.message.reply_text("⏳ Бэктест уже идёт, подождите.")
        return
    async with _bt_lock:
        if context.args:
            syms = [context.args[0].upper()]
            await update.message.reply_text(f"🧪 {syms[0]}: бэктест pump/dump (до 1 мин)...")
        else:
            n = C.BACKTEST_TOP_N
            syms = await asyncio.to_thread(lambda: A.universe()[:n])
            await update.message.reply_text(
                f"🧪 Бэктест pump/dump по {len(syms)} токенам (~{C.PUMP_BACKTEST_BARS / 1440:.0f} дн.). "
                "Это займёт 1–3 минуты...")
        r = await asyncio.to_thread(backtest_many, syms)
    if not r:
        await update.message.reply_text("❌ Не удалось получить данные.")
        return
    await update.message.reply_text(format_backtest(r))


async def cmd_pd_why(update, context):
    if not _is_admin(update):
        return
    if not context.args:
        await update.message.reply_text("Использование: /pd_why EVAAUSDT")
        return
    if _bt_lock.locked():
        await update.message.reply_text("⏳ Бэктест уже идёт, подождите.")
        return
    sym = context.args[0].upper()
    if not sym.endswith("USDT"):
        sym += "USDT"
    async with _bt_lock:
        await update.message.reply_text(f"🔬 {sym}: разбираю причины отказов (до 1 мин)...")
        r = await asyncio.to_thread(why, sym)
    if not r:
        await update.message.reply_text("❌ Не удалось получить данные.")
        return
    await update.message.reply_text(format_why(r))


def _liq_on() -> bool:
    try:
        from engine import liq
        return bool(liq.STATE["connected"])
    except Exception:
        return False


def settings_text() -> str:
    return (
        f"🚀 <b>Pump/Dump</b>: {'вкл' if C.USE_PUMP_DETECTOR else 'выкл'} · "
        f"скор ≥{C.PUMP_MIN_SCORE} · режим: {current_mode()} · мягкие фильтры: {'да' if C.PUMP_SOFT else 'нет'}\n"
        f"Порог: {C.PUMP_MOVE_5M_PCT:g}%/5м, {C.PUMP_MOVE_15M_PCT:g}%/15м"
        f"{f', ⚡{C.PUMP_MOVE_3M_PCT:g}%/3м' if C.PUMP_MOVE_3M_PCT > 0 else ''} · объём ×{C.PUMP_VOL_X:g} · "
        f"оборот ≥{C.PUMP_MIN_TURNOVER_USDT / 1e6:g}M{'' if C.PUMP_MAX_TURNOVER_USDT >= 1e10 else ' до ' + format(C.PUMP_MAX_TURNOVER_USDT / 1e6, 'g') + 'M'}"
        f"{' · порог по размеру: да' if C.PUMP_SIZE_SCALE else ''}\n"
        f"Скан {C.PUMP_SCAN_INTERVAL_SECONDS} с · cooldown {C.PUMP_COOLDOWN_SECONDS // 60} мин · "
        f"макс. {C.PUMP_MAX_ALERTS_PER_HOUR}/час · пауза после {C.PUMP_PAUSE_AFTER_SL} SL\n"
        f"Контекст: тейкеры+L/S {'да' if C.PUMP_USE_CTX else 'нет'} · ликвидации "
        f"{('онлайн' if _liq_on() else 'нет связи') if C.PUMP_USE_LIQ else 'выкл'} · "
        f"накопление (OI↑, цена тихо): {'да' if C.PUMP_PRE else 'нет'}\n"
        f"Подсказки SL/TP: {'да' if C.PUMP_TRAIL else 'нет'} · reply: {'да' if C.REPLY_TO_SIGNAL else 'нет'} · "
        f"закреп: {'да' if C.PIN_ACTIVE_SIGNALS else 'нет'}\n"
    )


# ------------------------------------------------------------------ v8.1: rejimlar (bir buyruq bilan)
PRESETS: Dict[str, Dict[str, object]] = {
    # ko'p signal: filtrlar ballni kamaytiradi, rad etmaydi; tez impuls (3 daq.) yoqilgan
    "sensitive": {
        "PUMP_SOFT": True, "PUMP_STRICT": True, "PUMP_MOVE_3M_PCT": 2.0, "PUMP_FAST_VOL_X": 4.0,
        "PUMP_MOVE_5M_PCT": 2.5, "PUMP_MOVE_15M_PCT": 4.0, "PUMP_VOL_X": 2.5, "PUMP_MIN_SCORE": 55,
        "PUMP_MIN_ATR_MULT": 1.2, "PUMP_MAX_EXT_PCT": 20.0, "PUMP_MAX_RISK_PCT": 7.0,
        "PUMP_COOLDOWN_SECONDS": 900, "PUMP_SL_COOLDOWN_SECONDS": 3600, "PUMP_MAX_ALERTS_PER_SCAN": 4,
        "PUMP_MAX_ALERTS_PER_HOUR": 20, "PUMP_MAX_CANDIDATES": 25, "PUMP_SCAN_INTERVAL_SECONDS": 45,
        "PUMP_MIN_TURNOVER_USDT": 1000000.0, "PUMP_MAX_SPREAD_PCT": 0.5, "PUMP_RESID_MIN_RATIO": 0.5,
        "PUMP_PAUSE_AFTER_SL": 4, "PUMP_PAUSE_SECONDS": 1800,
    },
    # o'rtacha: ko'proq signal, lekin yuqoriroq ball chegarasi
    "balanced": {
        "PUMP_SOFT": True, "PUMP_STRICT": True, "PUMP_MOVE_3M_PCT": 2.5, "PUMP_FAST_VOL_X": 5.0,
        "PUMP_MOVE_5M_PCT": 3.0, "PUMP_MOVE_15M_PCT": 5.0, "PUMP_VOL_X": 3.0, "PUMP_MIN_SCORE": 62,
        "PUMP_MIN_ATR_MULT": 1.4, "PUMP_MAX_EXT_PCT": 15.0, "PUMP_MAX_RISK_PCT": 5.0,
        "PUMP_COOLDOWN_SECONDS": 1200, "PUMP_SL_COOLDOWN_SECONDS": 5400, "PUMP_MAX_ALERTS_PER_SCAN": 3,
        "PUMP_MAX_ALERTS_PER_HOUR": 12, "PUMP_MAX_CANDIDATES": 20, "PUMP_SCAN_INTERVAL_SECONDS": 60,
        "PUMP_MIN_TURNOVER_USDT": 2000000.0, "PUMP_MAX_SPREAD_PCT": 0.3, "PUMP_RESID_MIN_RATIO": 0.6,
        "PUMP_PAUSE_AFTER_SL": 3, "PUMP_PAUSE_SECONDS": 3600,
    },
    # eski (v8.0) qat'iy rejim: kam, lekin tanlangan signallar
    "strict": {
        "PUMP_SOFT": False, "PUMP_STRICT": True, "PUMP_MOVE_3M_PCT": 0.0, "PUMP_FAST_VOL_X": 4.0,
        "PUMP_MOVE_5M_PCT": 3.0, "PUMP_MOVE_15M_PCT": 5.0, "PUMP_VOL_X": 3.0, "PUMP_MIN_SCORE": 70,
        "PUMP_MIN_ATR_MULT": 1.4, "PUMP_MAX_EXT_PCT": 15.0, "PUMP_MAX_RISK_PCT": 5.0,
        "PUMP_COOLDOWN_SECONDS": 1800, "PUMP_SL_COOLDOWN_SECONDS": 7200, "PUMP_MAX_ALERTS_PER_SCAN": 2,
        "PUMP_MAX_ALERTS_PER_HOUR": 8, "PUMP_MAX_CANDIDATES": 15, "PUMP_SCAN_INTERVAL_SECONDS": 90,
        "PUMP_MIN_TURNOVER_USDT": 2000000.0, "PUMP_MAX_SPREAD_PCT": 0.3, "PUMP_RESID_MIN_RATIO": 0.6,
        "PUMP_PAUSE_AFTER_SL": 3, "PUMP_PAUSE_SECONDS": 3600,
    },
}
_MODE_RU = {"sensitive": "🔥 sensitive — максимум сигналов", "balanced": "⚖️ balanced — баланс",
            "strict": "🎯 strict — только самые чёткие (как v8.0)"}


def current_mode() -> str:
    """Joriy sozlamalar qaysi rejimga eng yaqin (mos kelgan kalitlar soni bo'yicha)."""
    best, bn = "custom", 0
    for name, kv in PRESETS.items():
        n = sum(1 for k, v in kv.items() if getattr(C, k, None) == v)
        if n > bn:
            best, bn = name, n
    return best if bn >= len(PRESETS["sensitive"]) - 3 else f"custom (≈{best})"


async def cmd_pd_mode(update, context):
    """/pd_mode [sensitive|balanced|strict] — barcha pump/dump chegaralarini bir buyruq bilan o'rnatadi."""
    if not _is_admin(update):
        return
    arg = (context.args[0].lower() if context.args else "")
    if arg not in PRESETS:
        lines = [f"Режим сейчас: <b>{current_mode()}</b>", ""]
        lines += [f"• /pd_mode {k} — {_MODE_RU[k]}" for k in PRESETS]
        lines += ["", "Режим меняет пороги, скор, лимиты и скан одной командой. Точная подстройка — /params."]
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return
    from engine import runtime_settings as RS
    bad = []
    for k, v in PRESETS[arg].items():
        ok, msg = RS.set_value(k, v, context.application)
        if not ok:
            bad.append(f"{k}: {msg}")
    txt = f"✅ Режим: <b>{_MODE_RU[arg]}</b>\n\n" + settings_text()
    if bad:
        txt += "\n⚠️ Не применилось:\n" + "\n".join(bad[:6])
    await update.message.reply_text(txt, parse_mode="HTML")


def register(app):
    """bot.py main() ichida chaqiriladi."""
    from telegram.ext import CommandHandler
    app.add_handler(CommandHandler("pd_scan", cmd_pd_scan))
    app.add_handler(CommandHandler("pd_check", cmd_pd_check))
    app.add_handler(CommandHandler("pd_stats", cmd_pd_stats))
    app.add_handler(CommandHandler("pd_detail", cmd_pd_detail))
    app.add_handler(CommandHandler("pd_backtest", cmd_pd_backtest))
    app.add_handler(CommandHandler("pd_why", cmd_pd_why))
    app.add_handler(CommandHandler("pd_mode", cmd_pd_mode))
    if not C.USE_PUMP_DETECTOR:
        logger.info("Pump detektori hozir o'chirilgan (/params orqali yoqish mumkin)")
    interval = max(30, C.PUMP_SCAN_INTERVAL_SECONDS)
    first = interval - (time.time() % interval) + 5
    app.job_queue.run_repeating(_job_scan, interval=interval, first=first, name="pump_scan")
    app.job_queue.run_repeating(_job_eval, interval=300, first=90, name="pump_eval")
    logger.info(f"Pump detektori ishga tushdi: har {interval} s")
