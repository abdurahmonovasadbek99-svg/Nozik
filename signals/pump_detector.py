"""
signals/pump_detector.py
PUMP / DUMP DETEKTORI (v9.1 Sniper & Independent).

BTC filtrlarisiz ishlaydi. Faqat hajm, orderbook, taker bosimi va 1h trendga qarab
o'z mustaqil harakatini qilayotgan coinlarni topadi.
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
from engine import bybit as A

logger = logging.getLogger("nozik.pump")

TF = "pump"
EVAL_INTERVAL = "5"
HIST_SECONDS = 25 * 60
PRE_RATIO = 0.6
IMPULSE_SL_FRAC = 0.5
MAX_RETRACE = 0.40

_HIST: Dict[str, Deque[Tuple[float, float, float]]] = {}
_MEM_SENT: Dict[Tuple[str, str], float] = {}
_DATA_LOCK = threading.RLock()
_TK: Dict[str, dict] = {}
STATE = {"scans": 0, "first_ts": 0.0, "last_ts": 0.0, "universe": 0,
         "candidates": 0, "alerts": 0, "last_error": ""}


@dataclass
class Alert:
    symbol: str
    kind: str
    side: str
    score: int
    entry: float
    sl: float
    tp1: float
    tp2: float
    rr1: float
    rr2: float
    risk_pct: float
    ts: int
    ch5: float = 0.0
    ch15: float = 0.0
    vol_x: float = 0.0
    peak_x: float = 0.0
    oi_chg: Optional[float] = None
    ext: float = 0.0
    retr: float = 0.0
    turn24: float = 0.0
    breakout: Optional[bool] = None
    tp3: Optional[float] = None
    rr3: Optional[float] = None
    trend: Optional[str] = None
    line_broken: Optional[bool] = None
    spread: Optional[float] = None
    funding: Optional[float] = None
    pressure: float = 0.0
    ob_share: Optional[float] = None
    move_atr: float = 0.0
    taker: Optional[float] = None
    crowd: Optional[float] = None
    liq_with: float = 0.0
    liq_against: float = 0.0
    xex_line: str = ""
    reasons: List[str] = field(default_factory=list)
    candles: list = field(default_factory=list)
    tf: str = TF


def _f(x) -> float:
    try: return float(x)
    except (TypeError, ValueError): return 0.0


def size_factor(turn: float) -> float:
    if not C.PUMP_SIZE_SCALE or not turn: return 1.0
    for lim, f in ((3e9, 0.35), (1e9, 0.45), (3e8, 0.6), (1e8, 0.8)):
        if turn >= lim: return f
    return 1.0


def fetch_tickers() -> Optional[List[dict]]:
    d = A._get("https://api.bybit.com/v5/market/tickers", {"category": "linear"})
    if not d or d.get("retCode") != 0: return None
    return d["result"]["list"]


def _update_history_unlocked(items: List[dict], now: float) -> List[Tuple[str, float, float]]:
    uni: List[Tuple[str, float, float]] = []
    seen = set()
    for t in items:
        sym = t.get("symbol", "")
        if not sym.endswith("USDT") or A.excluded(sym): continue
        price, turn = _f(t.get("lastPrice")), _f(t.get("turnover24h"))
        if price <= 0 or not (C.PUMP_MIN_TURNOVER_USDT <= turn <= C.PUMP_MAX_TURNOVER_USDT): continue
        oi = _f(t.get("openInterestValue"))
        bid, ask = _f(t.get("bid1Price")), _f(t.get("ask1Price"))
        _TK[sym] = {
            "spread": ((ask - bid) / ((ask + bid) / 2) * 100) if bid > 0 and ask >= bid else None,
            "funding": (_f(t.get("fundingRate")) * 100) if t.get("fundingRate") not in (None, "") else None,
            "turn": turn,
        }
        h = _HIST.setdefault(sym, deque())
        h.append((now, price, oi))
        while h and h[0][0] < now - HIST_SECONDS: h.popleft()
        seen.add(sym)
        uni.append((sym, price, turn))
    for sym in list(_HIST):
        if sym not in seen:
            del _HIST[sym]
            _TK.pop(sym, None)
    return uni


def _update_history(items: List[dict], now: float) -> List[Tuple[str, float, float]]:
    with _DATA_LOCK: return _update_history_unlocked(items, now)


def _at(sym: str, secs_ago: float, now: float, tol: float):
    best, bd = None, tol + 1
    with _DATA_LOCK: snaps = list(_HIST.get(sym, ()))
    for snap in snaps:
        d = abs(snap[0] - (now - secs_ago))
        if d < bd: best, bd = snap, d
    return best if bd <= tol else None


def _prefilter(now: float, uni: List[Tuple[str, float, float]]) -> List[Tuple[float, str, float]]:
    out = []
    for sym, price, turn in uni:
        r = 0.0
        sf = size_factor(turn)
        h5, h15 = _at(sym, 300, now, 100), _at(sym, 900, now, 150)
        if getattr(C, "PUMP_MOVE_3M_PCT", 0) > 0:
            h3 = _at(sym, 180, now, 70)
            if h3 and h3[1] > 0: r = max(r, abs(price / h3[1] - 1) * 100 / (C.PUMP_MOVE_3M_PCT * sf))
        if h5 and h5[1] > 0: r = max(r, abs(price / h5[1] - 1) * 100 / (C.PUMP_MOVE_5M_PCT * sf))
        if h15 and h15[1] > 0: r = max(r, abs(price / h15[1] - 1) * 100 / (C.PUMP_MOVE_15M_PCT * sf))
        if r >= PRE_RATIO: out.append((r, sym, turn))
    out.sort(reverse=True)
    return out[:C.PUMP_MAX_CANDIDATES]


def _oi_change(sym: str, now: float) -> Optional[float]:
    with _DATA_LOCK:
        cur = _HIST.get(sym)
        last = cur[-1] if cur else None
    if not last or last[2] <= 0: return None
    old = _at(sym, 900, now, 150) or _at(sym, 300, now, 100)
    if not old or old[2] <= 0: return None
    return (last[2] / old[2] - 1) * 100


def _base_volume(base: list) -> float:
    vs = sorted(x[5] for x in base)
    if not vs: return 0.0
    frac = float(C.PUMP_BASE_TRIM) if len(vs) >= 100 else 0.10
    k = max(1, int(len(vs) * frac))
    trimmed = vs[:-k]
    m = sum(trimmed) / len(trimmed) if trimmed else 0.0
    return m if m > 0 else sum(vs) / len(vs)


def _atr_robust(c: list, start: int, end: int, trim: float = 0.15) -> float:
    trs = []
    for k in range(max(1, start), end):
        x, pc = c[k], c[k - 1][4]
        trs.append(max(x[2] - x[3], abs(x[2] - pc), abs(x[3] - pc)))
    if not trs: return 0.0
    trs.sort()
    cut = int(len(trs) * trim)
    kept = trs[:len(trs) - cut] if cut and len(trs) - cut >= 5 else trs
    return sum(kept) / len(kept)


def win_len() -> int:
    return max(60, int(C.PUMP_BASE_MINUTES) + 30)


def _pressure(cs: list) -> float:
    num = den = 0.0
    for x in cs:
        rng, v = x[2] - x[3], x[5]
        if rng > 0 and v > 0:
            num += v * (2 * (x[4] - x[3]) / rng - 1)
            den += v
    return num / den if den > 0 else 0.0


def _is_breakout(c5: list, price: float, up: bool) -> Optional[bool]:
    n = C.PUMP_BREAKOUT_HOURS * 12
    prior = c5[-(n + 6):-6] if c5 else []
    if len(prior) < 24: return None
    return price > max(x[2] for x in prior) if up else price < min(x[3] for x in prior)


def _ema(vals: list, n: int) -> float:
    k = 2.0 / (n + 1)
    e = vals[0]
    for v in vals[1:]: e = v * k + e * (1 - k)
    return e


def _swings(c: list, high: bool, k: int = 2) -> List[Tuple[int, float]]:
    out = []
    for i in range(k, len(c) - k):
        v = c[i][2] if high else c[i][3]
        ok = True
        for j in range(i - k, i + k + 1):
            if j == i: continue
            if j < i: bad = (c[j][2] > v) if high else (c[j][3] < v)
            else: bad = (c[j][2] >= v) if high else (c[j][3] <= v)
            if bad:
                ok = False
                break
        if ok: out.append((i, v))
    return out


def trend_ctx(c1h: Optional[list], price: float, up: bool) -> Optional[dict]:
    if not c1h or len(c1h) < 55: return None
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
        descending_ok = (v2 < v1) if up else (v2 > v1)
        if descending_ok:
            n_now = len(c)
            line = v2 + (v2 - v1) / (i2 - i1) * (n_now - i2)
            buf = C.PUMP_LINE_BUFFER
            broken = price > line * (1 + buf) if up else price < line * (1 - buf)
    return {"trend": trend, "gap": gap, "against": against, "line": line, "broken": broken}


def evaluate(symbol: str, c: list, oi_chg: Optional[float] = None, regime: str = "neutral",
             turn24: float = 0.0, now_ms: Optional[int] = None,
             c5: Optional[list] = None, c1h: Optional[list] = None,
             tk: Optional[dict] = None, ob: Optional[float] = None,
             ctx: Optional[dict] = None, xc: Optional[dict] = None) -> dict:
    """v9.1: BTC tekshiruvlari olib tashlandi. Faqat o'z kuchiga qarab ishlaydi."""
    sf = size_factor(turn24 or ((tk or {}).get("turn") or 0.0))
    T5, T15, VX = C.PUMP_MOVE_5M_PCT * sf, C.PUMP_MOVE_15M_PCT * sf, C.PUMP_VOL_X
    T3 = getattr(C, "PUMP_MOVE_3M_PCT", 0) * sf
    m: dict = {"symbol": symbol, "size_f": sf, "t5": T5, "t15": T15, "t3": T3}
    if not c or len(c) < 50: return {"alert": None, "reject": "недостаточно истории 1m", "m": m}

    soft = bool(C.PUMP_SOFT)
    penalty = 0.0
    pen_reasons: List[str] = []

    def _gate(msg: str, pts: float):
        nonlocal penalty
        if soft:
            penalty += pts
            pen_reasons.append(f"−{pts:g}: {msg}")
            return None
        return {"alert": None, "reject": msg, "m": m}

    price = c[-1][4]
    last5, last15, last30 = c[-5:], c[-15:], c[-30:]
    nb = max(40, min(int(C.PUMP_BASE_MINUTES), len(c) - 5))
    base = c[-(5 + nb):-5]
    ch5 = (price / last5[0][1] - 1) * 100
    ch15 = (price / last15[0][1] - 1) * 100
    ch3 = (price / c[-3][1] - 1) * 100
    r5, r15 = abs(ch5) / T5, abs(ch15) / T15
    r3 = abs(ch3) / T3 if T3 > 0 else 0.0
    m.update(price=price, ch5=ch5, ch15=ch15, ch3=ch3)
    if max(r5, r15, r3) < 1:
        return {"alert": None, "reject": f"движение ниже порога ({ch5:+.1f}% / 5м, {ch15:+.1f}% / 15м)", "m": m}

    fast = r3 > max(r5, r15) and r3 >= 1
    if not fast and ch5 * ch15 < 0 and r15 > r5:
        return {"alert": None, "reject": f"направления 5м и 15м расходятся", "m": m}
    if C.PUMP_COUNTER15_FRAC > 0 and ch5 * ch15 < 0 and r15 >= C.PUMP_COUNTER15_FRAC and abs(ch5) < abs(ch15) * 1.2:
        return {"alert": None, "reject": f"отскок против 15м", "m": m}
    
    up = (ch3 > 0) if fast else ((ch5 if r5 >= r15 else ch15) > 0)
    side, kind = ("LONG", "PUMP") if up else ("SHORT", "DUMP")
    m["fast"] = fast

    base_v = _base_volume(base)
    if base_v <= 0: return {"alert": None, "reject": "нет базового объёма", "m": m}
    vol_x = (sum(x[5] for x in last5) / 5) / base_v
    if fast:
        vol_x = max(vol_x, (sum(x[5] for x in c[-3:]) / 3) / base_v)
        VX = max(VX, C.PUMP_FAST_VOL_X)
    peak_x = max(x[5] for x in last5) / base_v
    win_turn = sum(x[5] * x[4] for x in last5)
    m.update(vol_x=vol_x, peak_x=peak_x, win_turn=win_turn)
    if vol_x < VX: return {"alert": None, "reject": f"объём x{vol_x:.1f} < x{VX:g}", "m": m}
    if win_turn < C.PUMP_MIN_WINDOW_TURNOVER_USDT: return {"alert": None, "reject": f"оборот за 5 мин мал", "m": m}

    spread = tk.get("spread") if tk else None
    funding = tk.get("funding") if tk else None
    if spread is not None:
        m["spread"] = spread
        if C.PUMP_MAX_SPREAD_PCT > 0 and spread > C.PUMP_MAX_SPREAD_PCT: return {"alert": None, "reject": f"спред {spread:.2f}% > {C.PUMP_MAX_SPREAD_PCT:g}%", "m": m}

    atr_base = _atr_robust(c, len(c) - 5 - max(14, int(C.PUMP_ATR_WINDOW)), len(c) - 5, 0.30 if C.PUMP_ATR_WINDOW >= 60 else 0.15)
    move_atr = 0.0
    if atr_base > 0:
        move_atr = max(abs(price - last5[0][1]) / (atr_base * math.sqrt(5)),
                       abs(price - last15[0][1]) / (atr_base * math.sqrt(15)),
                       abs(price - c[-3][1]) / (atr_base * math.sqrt(3)))
        m["move_atr"] = move_atr
        if C.PUMP_MIN_ATR_MULT > 0 and move_atr < C.PUMP_MIN_ATR_MULT:
            msg = f"движение всего {move_atr:.1f}×ATR < {C.PUMP_MIN_ATR_MULT:g}×ATR"
            if soft and move_atr >= 0.6 * C.PUMP_MIN_ATR_MULT: _gate(msg, 6)
            else: return {"alert": None, "reject": msg, "m": m}

    lo30, hi30 = min(x[3] for x in last30), max(x[2] for x in last30)
    ext = (price / lo30 - 1) * 100 if up else (hi30 / price - 1) * 100
    m["ext"] = ext
    if ext > C.PUMP_MAX_EXT_PCT: return {"alert": None, "reject": f"уже ушла на {ext:.0f}% за 30 мин", "m": m}

    # v9.1: BTC tekshiruvi olib tashlandi (sobiq corr/beta qismi o'chirildi)

    iw, i_lo, i_hi = None, 0, 0
    for n_w in (15, 8, 5):
        w = c[-n_w:]
        a_lo = min(range(len(w)), key=lambda i: w[i][3])
        a_hi = max(range(len(w)), key=lambda i: w[i][2])
        if (up and a_lo <= a_hi) or ((not up) and a_hi <= a_lo):
            iw, i_lo, i_hi = w, a_lo, a_hi
            break
    if iw is None: return {"alert": None, "reject": "нет чистого импульса", "m": m}
    if up:
        start, peak = iw[i_lo][3], iw[i_hi][2]
        imp = peak - start
        retr = (peak - price) / imp if imp > 0 else 1.0
    else:
        start, peak = iw[i_hi][2], iw[i_lo][3]
        imp = start - peak
        retr = (price - peak) / imp if imp > 0 else 1.0
    m["retr"] = retr
    if imp <= 0: return {"alert": None, "reject": "нет импульса", "m": m}
    max_ret = 0.5 if soft else MAX_RETRACE
    if retr > max_ret: return {"alert": None, "reject": f"откат {retr * 100:.0f}% импульса", "m": m}

    if C.PUMP_MAX_WICK_FRAC > 0 and atr_base > 0:
        for x in c[-2:]:
            rng = x[2] - x[3]
            if rng < 0.8 * atr_base: continue
            wick = (x[2] - max(x[1], x[4])) if up else (min(x[1], x[4]) - x[3])
            if wick / rng > C.PUMP_MAX_WICK_FRAC:
                r_ = _gate(f"длинная тень ({wick / rng * 100:.0f}%)", 5)
                if r_: return r_
                break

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
        r_ = _gate(f"вертикальный всплеск без отката ({pb * 100:.0f}%)", C.PUMP_VERT_PENALTY)
        if r_: return r_

    atr = sum(max(x[2] - x[3], abs(x[2] - c[k - 1][4]), abs(x[3] - c[k - 1][4]))
              for k, x in enumerate(c[-14:], start=len(c) - 14)) / 14
    struct = abs(price - (min(x[3] for x in c[-10:]) if up else max(x[2] for x in c[-10:])))
    risk = max(IMPULSE_SL_FRAC * imp, struct) + C.PUMP_SL_ATR * atr
    risk_pct = risk / price * 100
    m["risk_pct"] = risk_pct
    if risk_pct > C.PUMP_MAX_RISK_PCT: return {"alert": None, "reject": f"риск {risk_pct:.1f}% > {C.PUMP_MAX_RISK_PCT:g}%", "m": m}
    if risk_pct < max(0.2, 0.5 * sf): return {"alert": None, "reject": f"риск {risk_pct:.2f}% слишком мал", "m": m}
    
    sgn = 1 if up else -1
    sl, tp1, tp2 = price - sgn * risk, price + sgn * risk, price + sgn * 2 * risk
    cost_r = sim.cost_r(price, sl, C.FEE_PCT, C.SLIPPAGE_PCT)
    m["cost_r"] = cost_r
    if cost_r > C.PUMP_MAX_COST_R: return {"alert": None, "reject": f"издержки {cost_r:.2f}R > {C.PUMP_MAX_COST_R:.2f}R", "m": m}

    n_dir = sum(1 for x in c[-4:] if (x[4] > x[1]) == up)
    breakout = _is_breakout(c5, price, up) if c5 else None
    pr = _pressure(last5)
    aligned_p = pr if up else -pr
    m["pressure"] = aligned_p
    m["breakout"] = breakout
    
    if C.PUMP_STRICT:
        checks = []
        if n_dir < 3 or (c[-2][4] > c[-2][1]) != up: checks.append(("нет продолжения", 4))
        if aligned_p < C.PUMP_MIN_PRESSURE: checks.append((f"давление слабое", 5))
        if oi_chg is not None and oi_chg <= -2.0: checks.append((f"OI {oi_chg:+.1f}%", 6))
        if breakout is False: checks.append((f"нет пробоя", 5))
        for msg_, pts_ in checks:
            r_ = _gate(msg_, pts_)
            if r_: return r_

    tc = trend_ctx(c1h, price, up) if (C.PUMP_TREND_FILTER and c1h) else None
    newcoin = False
    if C.PUMP_TREND_FILTER and C.PUMP_REQUIRE_TREND_DATA and c1h is not None and not tc:
        if not C.PUMP_NEWCOIN_ALLOW: return {"alert": None, "reject": "нет данных 1ч", "m": m}
        newcoin = True
        m["newcoin"] = True
    
    if tc:
        m.update(trend=tc["trend"], line_broken=tc["broken"])
        if soft:
            if tc["against"] and C.PUMP_TREND_HARD and not (C.PUMP_ALLOW_REVERSAL and tc["broken"]):
                return {"alert": None, "reject": f"против 1ч тренда", "m": m}
            if tc["against"]:
                pts_ = C.PUMP_TREND_BROKEN_PENALTY if tc["broken"] else C.PUMP_TREND_AGAINST_PENALTY
                penalty += pts_
                pen_reasons.append(f"−{pts_}: против 1ч тренда")
            elif tc["line"] is not None and tc["broken"] is False:
                penalty += 3
                pen_reasons.append(f"−3: цена не пробила линию тренда")
        else:
            if tc["against"] and not C.PUMP_ALLOW_REVERSAL: return {"alert": None, "reject": f"против 1ч тренда", "m": m}
            if tc["line"] is not None and tc["broken"] is False: return {"alert": None, "reject": f"цена не пробила линию тренда", "m": m}
            if tc["against"] and tc["line"] is None: return {"alert": None, "reject": f"против 1ч тренда", "m": m}

    reasons: List[str] = []
    score = 30.0
    mr = max(r5, r15, r3)
    score += min(20.0, 10 + (mr - 1) * 10)
    reasons.append(f"Движение {ch5:+.1f}% / 5м, {ch15:+.1f}% / 15м")
    if fast: reasons.append(f"⚡ Быстрый импульс {ch3:+.1f}% за 3м")
    vr = vol_x / VX
    score += min(20.0, 10 + (vr - 1) * 10)
    reasons.append(f"Объём x{vol_x:.1f} (пик x{peak_x:.1f})")
    if oi_chg is not None:
        if oi_chg >= 1.0:
            score += 10
            reasons.append(f"OI {oi_chg:+.1f}% — новые позиции")
        elif oi_chg <= -1.0:
            score -= 5
            reasons.append(f"OI {oi_chg:+.1f}% — закрытие")
        else: reasons.append(f"OI {oi_chg:+.1f}%")
    if 0.05 <= retr <= 0.30:
        score += 5
        reasons.append(f"Откат {retr * 100:.0f}%")
    if n_dir >= 3: score += 5
    if breakout:
        score += 10
        reasons.append(f"Пробой диапазона")
    if ext > 0.6 * C.PUMP_MAX_EXT_PCT:
        score -= 10
        reasons.append(f"Уже ушла {ext:.0f}%")
    if tc:
        if not tc["against"]:
            if tc["trend"] != "flat":
                score += 8
                reasons.append("По 1ч тренду")
            if tc["broken"]:
                score += 4
                reasons.append("Пробой линии тренда")
        elif not soft:
            score -= 5
            reasons.append("Разворот")
    if newcoin:
        score -= C.PUMP_NEWCOIN_PENALTY
        reasons.append(f"Новый коин")
    if aligned_p >= 0.35:
        score += 5
        reasons.append(f"Давление {aligned_p:+.2f}")
    
    if funding is not None:
        m["funding"] = funding
        if (up and funding >= C.PUMP_FUNDING_EXTREME) or ((not up) and funding <= -C.PUMP_FUNDING_EXTREME):
            score -= 8
            reasons.append(f"Funding {funding:+.2f}%")
    if ob is not None:
        m["ob_share"] = ob
        if ob >= C.PUMP_OB_GOOD:
            score += 5
            reasons.append(f"Стакан за движение")
        elif ob <= C.PUMP_OB_BAD:
            score -= 5
            reasons.append(f"Стакан против")
            
    if ctx:
        tk_s, crowd, lw, la = ctx.get("taker"), ctx.get("crowd"), ctx.get("liq_with", 0.0), ctx.get("liq_against", 0.0)
        if tk_s is not None:
            m["taker"] = tk_s
            if C.PUMP_STRICT and tk_s <= C.PUMP_TAKER_REJECT:
                r_ = _gate(f"тейкеры против движения", 8)
                if r_: return r_
            if tk_s >= C.PUMP_TAKER_GOOD:
                score += 5
                reasons.append(f"Тейкеры за движение")
            elif tk_s <= C.PUMP_TAKER_BAD:
                score -= 6
                reasons.append(f"Тейкеры слабо")
        if crowd is not None:
            m["crowd"] = crowd
            if crowd >= C.PUMP_LS_CROWDED:
                score -= 4
                reasons.append(f"Толпа в эту сторону")
            elif crowd <= C.PUMP_LS_FUEL:
                score += 3
                reasons.append(f"Топливо для сквиза")
        if ctx.get("liq_ok"):
            m["liq"] = (lw, la)
            if lw >= C.PUMP_LIQ_MIN_USD:
                score += 5
                reasons.append(f"Ликвидации за движением")
            elif la >= C.PUMP_LIQ_MIN_USD and la > lw:
                score -= 5
                reasons.append(f"Ликвидации против")
                
    xex_line = ""
    if xc:
        from engine import xex
        xadj, xtxt = xex.score_move(xc)
        m["xex"] = xc.get("line", "")
        xex_line = xc.get("line", "").replace("Биржи: ", "", 1)
        if (C.XEX_REJECT_ONLY_BYBIT and C.PUMP_STRICT and xc["n"] >= 2 and not xc["agree"]):
            return {"alert": None, "reject": "движение только на Bybit", "m": m}
        if xadj: score += xadj
        if xtxt: reasons.append(xtxt)
        if xc.get("prem") is not None and abs(xc["prem"]) >= 0.5:
            reasons.append(f"Цена Bybit отличается на {xc['prem']:+.2f}%")
            
    if penalty:
        score -= penalty
        reasons.extend(pen_reasons)
        m["penalty"] = penalty
        
    score_i = max(0, min(100, int(round(score))))
    m["score"] = score_i
    if score_i < C.PUMP_MIN_SCORE: return {"alert": None, "reject": f"скор {score_i} < {C.PUMP_MIN_SCORE}", "m": m}

    tp3 = rr3 = None
    strong = (C.PUMP_TP3_ENABLED and score_i >= C.PUMP_TP3_MIN_SCORE and vol_x >= C.PUMP_TP3_VOL_X
              and breakout is True and mr >= 1.2 and (oi_chg is None or oi_chg
