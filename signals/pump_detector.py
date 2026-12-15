"""
signals/pump_detector.py
PUMP / DUMP DETEKTORI (v10.0 Pullback Edition).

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
from signals import algo_base as AB, algo_pump, algo_dump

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
STATE = {"rejects": [], "scans": 0, "first_ts": 0.0, "last_ts": 0.0, "universe": 0,
         "candidates": 0, "alerts": 0, "last_error": "", "last_dur": 0.0}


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
    sent_ts: int = 0
    limit: bool = False   # True = LIMIT (pullback) kirish, kutish rejimi
    mkt: float = 0.0      # signal paytidagi bozor narxi
    peak: float = 0.0     # impuls cho'qqisi
    # --- v11 ---
    algo: str = ""        # "pump" | "dump"
    setup: str = ""       # "flag" | "limit" | "market"
    day_chg: Optional[float] = None
    eff: Optional[float] = None        # impuls % / hajm ×  (past = yutilish)
    depth: float = 0.0                 # pauza chuqurligi (impuls ulushi)
    stretch: Optional[float] = None
    compress: Optional[float] = None
    pause_vr: Optional[float] = None
    chase: float = 0.0
    imp_pct: float = 0.0
    trig_lvl: Optional[float] = None
    pause_n: int = 0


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
            "chg24": (_f(t.get("price24hPcnt")) * 100) if t.get("price24hPcnt") not in (None, "") else None,
            "hi24": _f(t.get("highPrice24h")) or None,
            "lo24": _f(t.get("lowPrice24h")) or None,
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


def _excursion(sym: str, secs: float, now: float, price: float, up: bool) -> float:
    """Oxirgi `secs` soniyadagi eng katta siljish % (snapshotlar bo'yicha) — pauza paytida ham impulsni ko'radi."""
    with _DATA_LOCK:
        snaps = list(_HIST.get(sym, ()))
    win = [x for x in snaps if x[0] >= now - secs]
    if not win:
        return 0.0
    start = win[0][1]
    if start <= 0:
        return 0.0
    ext = max([x[1] for x in win] + [price]) if up else min([x[1] for x in win] + [price])
    return max(0.0, (ext / start - 1) * 100 if up else (1 - ext / start) * 100)


def _prefilter(now: float, uni: List[Tuple[str, float, float]]) -> List[Tuple[float, str, float]]:
    """v11: har tomon (pump/dump) o'z chegarasi bilan; impuls pauzaga o'tganda ham nomzod bo'lib qoladi."""
    out = []
    for sym, price, turn in uni:
        r = 0.0
        sf = size_factor(turn)
        for up in (True, False):
            for secs, key in ((180, "MOVE_3M_PCT"), (300, "MOVE_5M_PCT"), (900, "MOVE_15M_PCT")):
                thr = AB.cfg(up, key, 0)
                if thr > 0:
                    r = max(r, _excursion(sym, secs, now, price, up) / (thr * sf))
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
             ctx: Optional[dict] = None, xc: Optional[dict] = None,
             min_score: Optional[float] = None, score_slack: float = 0.0,
             style: Optional[str] = None, bt: bool = False) -> dict:
    """v11: PUMP (LONG) va DUMP (SHORT) alohida algoritmlar (algo_pump / algo_dump).
    Yo'nalish — har tomonning O'Z trigger chegaralariga ko'ra tanlanadi. Kirish uslubi: config.ENTRY_STYLE."""
    sf = size_factor(turn24 or ((tk or {}).get("turn") or 0.0))
    m: dict = {"symbol": symbol, "size_f": sf}
    if not c or len(c) < 50:
        return {"alert": None, "reject": "недостаточно истории 1m", "m": m}

    style = style or str(getattr(C, "ENTRY_STYLE", "flag"))
    flag = style == "flag"
    price = c[-1][4]
    last5, last15, last30 = c[-5:], c[-15:], c[-30:]
    nb = max(40, min(int(C.PUMP_BASE_MINUTES), len(c) - 5))
    base = c[-(5 + nb):-5]
    ch5 = (price / last5[0][1] - 1) * 100
    ch15 = (price / last15[0][1] - 1) * 100
    ch3 = (price / c[-3][1] - 1) * 100
    m.update(price=price, ch5=ch5, ch15=ch15, ch3=ch3)

    def exc(n: int, up_: bool) -> float:
        """Oxirgi n sham ichidagi MAKSIMAL siljish % (flag uslubida pauzadan keyin ham impuls o'lchamini saqlaydi)."""
        w = c[-n:]
        o0 = w[0][1]
        return (max(x[2] for x in w) / o0 - 1) * 100 if up_ else (1 - min(x[3] for x in w) / o0) * 100

    def ratios(up_: bool):
        s = 1 if up_ else -1
        T3, T5, T15 = AB.cfg(up_, "MOVE_3M_PCT", 0) * sf, AB.cfg(up_, "MOVE_5M_PCT") * sf, AB.cfg(up_, "MOVE_15M_PCT") * sf
        if flag:
            e3, e5, e15 = exc(3, up_), exc(5, up_), exc(15, up_)
        else:
            e3, e5, e15 = s * ch3, s * ch5, s * ch15
        r3 = max(0.0, e3) / T3 if T3 > 0 else 0.0
        return (r3, max(0.0, e5) / T5, max(0.0, e15) / T15), (T3, T5, T15)

    (rp, tp_), (rd, td_) = ratios(True), ratios(False)
    mp, md = max(rp), max(rd)
    up = mp >= md
    (r3, r5, r15), (T3, T5, T15) = (rp, tp_) if up else (rd, td_)
    m.update(t5=T5, t15=T15, t3=T3)
    if max(mp, md) < 1:
        return {"alert": None, "reject": f"движение ниже порога ({ch5:+.1f}% / 5м, {ch15:+.1f}% / 15м)", "m": m}
    mr = max(r3, r5, r15)
    side, kind = ("LONG", "PUMP") if up else ("SHORT", "DUMP")
    algo = algo_pump if up else algo_dump
    fast = r3 > max(r5, r15) and r3 >= 1
    m.update(fast=fast, side=side)
    if not flag:
        if not fast and ch5 * ch15 < 0 and r15 > r5:
            return {"alert": None, "reject": "направления 5м и 15м расходятся", "m": m}
        if (C.PUMP_COUNTER15_FRAC > 0 and ch5 * ch15 < 0 and abs(ch15) / T15 >= C.PUMP_COUNTER15_FRAC
                and abs(ch5) < abs(ch15) * 1.2):
            return {"alert": None, "reject": "отскок против 15м", "m": m}

    base_v = _base_volume(base)
    if base_v <= 0:
        return {"alert": None, "reject": "нет базового объёма", "m": m}

    # ---- импульс и пауза ----
    imp = AB.find_impulse(c, up)
    if imp is None:
        return {"alert": None, "reject": "нет чистого импульса", "m": m}
    pz = AB.pause_info(c, imp, up)
    vs = AB.vol_stats(c, base_v, imp, pz)
    retr = ((imp["peak"] - price) if up else (price - imp["peak"])) / imp["imp"]
    imp_pct = imp["imp"] / imp["start"] * 100 if imp["start"] > 0 else 0.0
    m.update(retr=retr, depth=pz["depth"], imp_pct=imp_pct, pause_n=pz["n_closed"])

    vol_last = (sum(x[5] for x in last5) / 5) / base_v
    if fast:
        vol_last = max(vol_last, (sum(x[5] for x in c[-3:]) / 3) / base_v)
    vol_x = max(vol_last, vs["imp_vol_x"]) if flag else vol_last
    VX = AB.cfg(up, "VOL_X")
    if fast:
        VX = max(VX, AB.cfg(up, "FAST_VOL_X"))
    m.update(vol_x=vol_x, peak_x=vs["peak_x"], vx_need=VX)
    if vol_x < VX:
        return {"alert": None, "reject": f"объём x{vol_x:.1f} < x{VX:g}", "m": m}
    seg_n = 15 if flag else 5
    win_turn = sum(x[5] * x[4] for x in c[-seg_n:])
    if win_turn < C.PUMP_MIN_WINDOW_TURNOVER_USDT:
        return {"alert": None, "reject": "оборот за окно мал", "m": m}

    spread = tk.get("spread") if tk else None
    funding = tk.get("funding") if tk else None
    day_chg = tk.get("chg24") if tk else None
    lo24 = tk.get("lo24") if tk else None
    if spread is not None:
        m["spread"] = spread
        if C.PUMP_MAX_SPREAD_PCT > 0 and spread > C.PUMP_MAX_SPREAD_PCT:
            return {"alert": None, "reject": f"спред {spread:.2f}% > {C.PUMP_MAX_SPREAD_PCT:g}%", "m": m}

    extra_pen, extra_reasons = 0.0, []
    atr_base = _atr_robust(c, len(c) - 5 - max(14, int(C.PUMP_ATR_WINDOW)), len(c) - 5,
                           0.30 if C.PUMP_ATR_WINDOW >= 60 else 0.15)
    move_atr = 0.0
    if atr_base > 0:
        move_atr = max(abs(price - last5[0][1]) / (atr_base * math.sqrt(5)),
                       abs(price - last15[0][1]) / (atr_base * math.sqrt(15)),
                       abs(price - c[-3][1]) / (atr_base * math.sqrt(3)),
                       imp["imp"] / (atr_base * math.sqrt(max(3, imp["n"]))))
        m["move_atr"] = move_atr
        mn_atr = AB.cfg(up, "MIN_ATR_MULT", 0)
        if mn_atr > 0 and move_atr < mn_atr:
            msg = f"движение всего {move_atr:.1f}×ATR < {mn_atr:g}×ATR"
            if move_atr >= 0.6 * mn_atr:
                extra_pen += 6
                extra_reasons.append(msg)
            else:
                return {"alert": None, "reject": msg, "m": m}

    lo30, hi30 = min(x[3] for x in last30), max(x[2] for x in last30)
    ext = (price / lo30 - 1) * 100 if up else (hi30 / price - 1) * 100
    max_ext = AB.cfg(up, "MAX_EXT_PCT")
    m["ext"] = ext
    if ext > max_ext:
        return {"alert": None, "reject": f"уже ушла на {ext:.0f}% за 30 мин", "m": m}
    if retr > 0.5:
        return {"alert": None, "reject": f"откат {retr * 100:.0f}% импульса", "m": m}

    atr = AB.atr14(c)
    # ---- FLAG: пауза -> пробой ----
    trig = {"ok": True, "lvl": None, "chase": 0.0}
    if flag:
        if pz["n_after"] == 0:
            return {"alert": None, "reject": "импульс ещё идёт — ждём паузу", "m": m}
        mp_n = int(AB.cfg(up, "FLAG_MIN_PAUSE"))
        if pz["n_closed"] < mp_n:
            return {"alert": None, "reject": f"пауза {pz['n_closed']}/{mp_n} мин — ждём", "m": m}
        if pz["n_after"] > int(AB.cfg(up, "FLAG_MAX_PAUSE")) + 1:
            return {"alert": None, "reject": f"пауза затянулась ({pz['n_after']} мин) — импульс остыл", "m": m}
        if pz["depth"] > AB.cfg(up, "FLAG_MAX_DEPTH"):
            return {"alert": None, "reject": f"откат внутри импульса {pz['depth'] * 100:.0f}% — импульс сломан", "m": m}
        trig = AB.flag_trigger(c, imp, pz, up, price, int(AB.cfg(up, "FLAG_TRIG_N")))
        m.update(trig_lvl=trig["lvl"], chase=trig["chase"])
        if not trig["ok"]:
            return {"alert": None, "reject": "пауза идёт — ждём пробой её границы", "m": m}
        if trig["chase"] > AB.cfg(up, "FLAG_MAX_CHASE"):
            return {"alert": None, "reject": f"пробой уже убежал ({trig['chase'] * 100:.0f}% импульса) — не гонимся", "m": m}
        geo = AB.geometry_flag(c, imp, pz, trig, up, price, atr)
    else:
        geo = AB.geometry_legacy(imp, up, price, retr, atr, style)
    if geo.get("err"):
        return {"alert": None, "reject": geo["err"], "m": m}
    entry, sl, risk, risk_pct, limit = geo["entry"], geo["sl"], geo["risk"], geo["risk_pct"], geo["limit"]
    sgn = 1 if up else -1
    m.update(risk_pct=risk_pct, limit=limit, entry=entry)
    if risk_pct > AB.cfg(up, "MAX_RISK_PCT"):
        return {"alert": None, "reject": f"риск {risk_pct:.1f}% > {AB.cfg(up, 'MAX_RISK_PCT'):g}%", "m": m}
    tp1, tp2 = entry + sgn * risk, entry + sgn * 2 * risk
    cost_r = sim.cost_r(entry, sl, C.FEE_PCT, C.SLIPPAGE_PCT)
    m["cost_r"] = cost_r
    if cost_r > C.PUMP_MAX_COST_R:
        return {"alert": None, "reject": f"издержки {cost_r:.2f}R > {C.PUMP_MAX_COST_R:.2f}R", "m": m}

    breakout = _is_breakout(c5, price, up) if c5 else None
    pr = _pressure(c[-8:] if flag else last5)
    aligned_p = pr if up else -pr
    m.update(pressure=aligned_p, breakout=breakout)

    tc = trend_ctx(c1h, price, up) if (C.PUMP_TREND_FILTER and c1h) else None
    newcoin = False
    if C.PUMP_TREND_FILTER and C.PUMP_REQUIRE_TREND_DATA and c1h is not None and not tc:
        if not C.PUMP_NEWCOIN_ALLOW:
            return {"alert": None, "reject": "нет данных 1ч", "m": m}
        newcoin = True
        m["newcoin"] = True
    if tc:
        m.update(trend=tc["trend"], line_broken=tc["broken"])
        if tc["against"] and C.PUMP_TREND_HARD and not (C.PUMP_ALLOW_REVERSAL and tc["broken"]):
            return {"alert": None, "reject": "против 1ч тренда", "m": m}

    # ---- контекст для алгоритма ----
    xadj, xtxt, xex_line = 0, "", ""
    if xc:
        from engine import xex
        xadj, xtxt = xex.score_move(xc)
        m["xex"] = xc.get("line", "")
        xex_line = xc.get("line", "").replace("Биржи: ", "", 1)
        if C.XEX_REJECT_ONLY_BYBIT and xc["n"] >= 2 and not xc["agree"]:
            return {"alert": None, "reject": "движение только на Bybit", "m": m}
    eff = imp_pct / max(vs["imp_vol_x"], 1.0) if vs["imp_vol_x"] > 0 else None
    cx = ctx or {}
    F = {
        "up": up, "price": price, "style": "flag" if flag else "legacy",
        "ch3": ch3, "ch5": ch5, "ch15": ch15, "fast": fast, "mr": mr,
        "vol_x": vol_x, "vx_need": VX, "imp_vol_x": vs["imp_vol_x"], "peak_x": vs["peak_x"],
        "pause_vr": vs["pause_vr"], "imp_pct": imp_pct, "eff": eff,
        "depth": pz["depth"], "retr": retr, "chase": trig["chase"],
        "ext": ext, "max_ext": max_ext, "move_atr": move_atr, "pressure": aligned_p,
        "breakout": breakout, "oi": oi_chg, "funding": funding, "day_chg": day_chg, "lo24": lo24,
        "compress": AB.compression(c, imp, atr_base), "stretch": AB.stretch_1h(c1h, price, up),
        "wick": AB.peak_wick(c, imp, up), "tc": tc, "newcoin": newcoin,
        "ob": ob, "taker": cx.get("taker"), "crowd": cx.get("crowd"),
        "liq_with": cx.get("liq_with", 0.0) or 0.0, "liq_against": cx.get("liq_against", 0.0) or 0.0,
        "liq_ok": bool(cx.get("liq_ok")), "xex_adj": xadj, "xex_txt": xtxt,
    }
    bad = algo.pre(F)
    if bad:
        return {"alert": None, "reject": bad, "m": m}
    if ob is not None: m["ob_share"] = ob
    if funding is not None: m["funding"] = funding
    if cx.get("taker") is not None: m["taker"] = cx["taker"]
    if cx.get("crowd") is not None: m["crowd"] = cx["crowd"]
    if day_chg is not None: m["day_chg"] = day_chg

    pts, reasons = algo.score(F)
    if extra_pen:
        pts -= extra_pen
        reasons.extend(f"−{extra_pen:g}: {t}" for t in extra_reasons)
    if flag:
        reasons.append(f"Вход: пробой паузы ({pz['n_closed']} мин, откат {pz['depth'] * 100:.0f}%) — по рынку")
    elif limit:
        reasons.append(f"Limit-вход: откат {C.PUMP_PB_FRAC * 100:.0f}% импульса")
    score_i = max(0, min(100, int(round(pts))))
    m["score"] = score_i

    fully = bt or (ob is not None) or (ctx is not None) or (xc is not None)
    if min_score is not None:
        need = min_score
    else:
        need = AB.cfg(up, "MIN_SCORE") - score_slack - (0 if fully else C.PUMP_PRE_SCORE_SLACK)
    m["need"] = need

    tp3 = rr3 = None
    strong = (C.PUMP_TP3_ENABLED and score_i >= C.PUMP_TP3_MIN_SCORE and vol_x >= C.PUMP_TP3_VOL_X
              and breakout is True and mr >= 1.2 and (oi_chg is None or oi_chg >= 0.0) and not (tc and tc["against"]))
    if strong:
        rr3 = float(C.PUMP_TP3_RR)
        tp3 = entry + sgn * rr3 * risk
        reasons.append(f"Сильный импульс → TP3 ({rr3:g}R)")

    tfms = sim.tf_ms(EVAL_INTERVAL)
    ts = int((now_ms or time.time() * 1000) // tfms * tfms)
    alert = Alert(
        symbol=symbol, kind=kind, side=side, score=score_i, entry=entry, sl=sl, tp1=tp1, tp2=tp2,
        rr1=1.0, rr2=2.0, risk_pct=risk_pct, ts=ts, ch5=ch5, ch15=ch15, vol_x=vol_x,
        peak_x=vs["peak_x"], oi_chg=oi_chg, ext=ext, retr=retr, turn24=turn24,
        breakout=breakout, reasons=reasons, tp3=tp3, rr3=rr3,
        trend=(tc["trend"] if tc else None), line_broken=(tc["broken"] if tc else None),
        spread=spread, funding=funding, pressure=aligned_p, ob_share=ob, move_atr=move_atr,
        candles=c[-60:], taker=cx.get("taker"), crowd=cx.get("crowd"),
        liq_with=F["liq_with"], liq_against=F["liq_against"],
        xex_line=xex_line, limit=limit, mkt=price, peak=imp["peak"],
        algo=("pump" if up else "dump"), setup=("flag" if flag else style),
        day_chg=day_chg, eff=eff, depth=pz["depth"], stretch=F["stretch"], compress=F["compress"],
        pause_vr=vs["pause_vr"], chase=trig["chase"], imp_pct=imp_pct, trig_lvl=trig["lvl"],
        pause_n=pz["n_closed"])
    if score_i < need:
        out = {"alert": None, "reject": f"скор {score_i} < {need:g}", "m": m}
        if (fully and getattr(C, "SHADOW_ENABLED", False) and not limit
                and score_i >= need - C.SHADOW_BAND):
            out["shadow"] = alert
        return out
    return {"alert": alert, "reject": None, "m": m}


def _recent(symbol: str, side: str, sec: int) -> bool:
    try:
        with db.tx() as conn:
            row = conn.execute("SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND sent_ts>=? LIMIT 1",
                               (symbol, TF, side, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception:
        return _MEM_SENT.get((symbol, side), 0) >= time.time() - sec


def _has_open(symbol: str, side: str) -> bool:
    """Shu coin va yo'nalishda ochiq (yoki limit kutayotgan) sdelka bormi."""
    try:
        with db.tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? "
                "AND status IN ('open','wait') LIMIT 1",
                (symbol, TF, side)).fetchone()
        return row is not None
    except Exception:
        return False


def _recent_opposite(symbol: str, side: str, sec: int) -> bool:
    if sec <= 0: return False
    other = "SHORT" if side == "LONG" else "LONG"
    try:
        with db.tx() as conn:
            row = conn.execute("SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND sent_ts>=? LIMIT 1",
                               (symbol, TF, other, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception:
        return _MEM_SENT.get((symbol, other), 0) >= time.time() - sec


def _recent_sl(symbol: str, side: str, sec: int) -> bool:
    if sec <= 0: return False
    try:
        with db.tx() as conn:
            row = conn.execute("SELECT 1 FROM signals WHERE symbol=? AND tf=? AND side=? AND status='sl' AND closed_ts>=? LIMIT 1",
                               (symbol, TF, side, int(time.time()) - sec)).fetchone()
        return row is not None
    except Exception:
        return False


def _fetch_1h_closed(sym: str) -> Optional[list]:
    c = A.bybit_klines(sym, "60", 120)
    time.sleep(0.1)
    return c[:-1] if c else None


def _sent_last_hour() -> int:
    try:
        with db.tx() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM signals WHERE tf=? AND sent_ts>=?", (TF, int(time.time()) - 3600)).fetchone()[0])
    except Exception:
        return 0


def _paused() -> bool:
    n, sec = C.PUMP_PAUSE_AFTER_SL, C.PUMP_PAUSE_SECONDS
    if n <= 0 or sec <= 0: return False
    try:
        with db.tx() as conn:
            rows = conn.execute("SELECT status, closed_ts FROM signals WHERE tf=? AND status NOT IN ('open','wait','missed') AND closed_ts IS NOT NULL ORDER BY closed_ts DESC LIMIT ?", (TF, n)).fetchall()
        return (len(rows) >= n and all(r[0] == "sl" for r in rows) and time.time() - int(rows[0][1]) < sec)
    except Exception:
        return False


SHADOW_TF = "pdsh"
SHADOW_QUEUE: List["Alert"] = []


def _shadow_room(sym: str, side: str) -> bool:
    """Soya signali: cheklovlar (soatiga, ochiq soni) va shu coin+tomonda yaqinda real/soya signal yo'qligi."""
    try:
        now = int(time.time())
        with db.tx() as conn:
            n_h = conn.execute("SELECT COUNT(*) FROM signals WHERE tf=? AND sent_ts>=?",
                               (SHADOW_TF, now - 3600)).fetchone()[0]
            n_open = conn.execute("SELECT COUNT(*) FROM signals WHERE tf=? AND status='open'",
                                  (SHADOW_TF,)).fetchone()[0]
            dup = conn.execute("SELECT 1 FROM signals WHERE symbol=? AND side=? AND tf IN (?,?) AND sent_ts>=? LIMIT 1",
                               (sym, side, TF, SHADOW_TF, now - C.PUMP_COOLDOWN_SECONDS)).fetchone()
            opn = conn.execute("SELECT 1 FROM signals WHERE symbol=? AND side=? AND tf IN (?,?) "
                               "AND status IN ('open','wait') LIMIT 1", (sym, side, TF, SHADOW_TF)).fetchone()
        return (n_h < C.SHADOW_MAX_PER_HOUR and n_open < C.SHADOW_MAX_OPEN and dup is None and opn is None)
    except Exception:
        return False


def mark_sent(a: Alert):
    _MEM_SENT[(a.symbol, a.side)] = time.time()


def _fetch_ob_share(sym: str, up: bool) -> Optional[float]:
    d = A._get("https://api.bybit.com/v5/market/orderbook", {"category": "linear", "symbol": sym, "limit": 25})
    time.sleep(0.1)
    try:
        if not d or d.get("retCode") != 0: return None
        r = d["result"]
        bids = sum(float(x[0]) * float(x[1]) for x in r.get("b", []))
        asks = sum(float(x[0]) * float(x[1]) for x in r.get("a", []))
        if bids + asks <= 0: return None
        share = bids / (bids + asks)
        return share if up else 1 - share
    except Exception:
        return None


def _full_eval(sym: str, c: list, oi: Optional[float], regime: str, turn: float, res: dict) -> dict:
    tk = _TK.get(sym)
    with ThreadPoolExecutor(max_workers=3) as ex:
        f5 = ex.submit(A.bybit_klines, sym, "5", 130)
        f1h = ex.submit(_fetch_1h_closed, sym) if C.PUMP_TREND_FILTER else None
        c5 = f5.result()
        c1h = (f1h.result() or []) if f1h else None
    res = evaluate(sym, c, oi, regime, turn, c5=c5, c1h=c1h, tk=tk)     # kontekst hali yo'q: chegara PRE_SLACK ga past
    a = res["alert"]
    if a:
        up = a.kind == "PUMP"
        share, ctx = None, None
        with ThreadPoolExecutor(max_workers=2) as ex:
            fob = ex.submit(_fetch_ob_share, sym, up) if C.PUMP_USE_ORDERBOOK else None
            fctx = None
            if C.PUMP_USE_CTX or C.PUMP_USE_LIQ:
                from engine import market_ctx
                fctx = ex.submit(market_ctx.pump_ctx, sym, up)
            share = fob.result() if fob else None
            ctx = fctx.result() if fctx else None
        xc = None
        if C.XEX_ENABLED:
            try:
                from engine import xex
                xc = xex.confirm_move(sym, up, a.ch5, a.ch15, bybit_px=(a.mkt or a.entry))
            except Exception:
                pass
        if share is not None or ctx or xc:
            res = evaluate(sym, c, oi, regime, turn, c5=c5, c1h=c1h, tk=tk, ob=share, ctx=ctx, xc=xc)
    return res


_PRE_SENT: Dict[str, float] = {}
_PRE_TIMES: Deque[float] = deque()
PRE_QUEUE: List[dict] = []
_PRE_CTX: Dict[str, dict] = {}

def pre_note(symbol: str, side: Optional[str] = None, now: Optional[float] = None) -> str:
    d = _PRE_CTX.get(symbol)
    now = now or time.time()
    if not d or now - d["ts"] > C.PUMP_PRE_NOTE_TTL_SEC: return ""
    mins = max(1, int((now - d["ts"]) / 60))
    arrow = {"up": "⬆️", "down": "⬇️", "none": ""}[d["bias"]]
    mark = ""
    if side and d["bias"] != "none":
        agree = (d["bias"] == "up") == (side.upper() == "LONG")
        mark = " ✅ совпадает" if agree else " ⚠️ против"
    return f"⏳ Накопление {mins} мин назад: OI {d['oi']:+.1f}% {arrow}{mark}".strip()


def pre_scan(now: float, uni: List[Tuple[str, float, float]], exclude: set) -> List[dict]:
    if not C.PUMP_PRE: return []
    while _PRE_TIMES and _PRE_TIMES[0] < now - 3600: _PRE_TIMES.popleft()
    room = C.PUMP_PRE_MAX_PER_HOUR - len(_PRE_TIMES)
    if room <= 0:
        STATE["rejects"] = [f"лимит {C.PUMP_MAX_ALERTS_PER_HOUR}/час исчерпан"]
        return []
    found = []
    for sym, price, turn in uni:
        if sym in exclude or now - _PRE_SENT.get(sym, 0.0) < C.PUMP_PRE_COOLDOWN_SEC: continue
        with _DATA_LOCK:
            h = _HIST.get(sym)
            hl = h[-1] if h else None
        if not hl or hl[2] < C.PUMP_PRE_MIN_OI_USD: continue
        old = _at(sym, 900, now, 150)
        if not old or old[1] <= 0 or old[2] <= 0: continue
        oi_ch = (hl[2] / old[2] - 1) * 100
        px_ch = (price / old[1] - 1) * 100
        if oi_ch >= C.PUMP_PRE_OI_PCT and abs(px_ch) <= C.PUMP_PRE_PRICE_PCT: found.append((oi_ch, sym, px_ch, turn))
    found.sort(reverse=True)
    out: List[dict] = []
    from engine import market_ctx
    for oi_ch, sym, px_ch, turn in found[:min(2, room)]:
        taker = market_ctx.taker_share(sym)
        ls = market_ctx.long_share(sym)
        tk = _TK.get(sym) or {}
        fund = tk.get("funding")
        vote = 0
        if taker is not None: vote += 1 if taker >= 0.58 else (-1 if taker <= 0.42 else 0)
        if ls is not None: vote += 1 if ls <= 0.42 else (-1 if ls >= 0.62 else 0)
        if fund is not None: vote += 1 if fund <= -0.05 else (-1 if fund >= 0.05 else 0)
        bias = "up" if vote >= 1 else ("down" if vote <= -1 else "none")
        _PRE_SENT[sym] = now
        _PRE_TIMES.append(now)
        d = {"symbol": sym, "oi": oi_ch, "px": px_ch, "taker": taker, "ls": ls,
             "funding": fund, "bias": bias, "turn": turn, "ts": now}
        _PRE_CTX[sym] = d
        out.append(d)
    for k in [k for k, v in _PRE_CTX.items() if now - v["ts"] > 4 * 3600]: _PRE_CTX.pop(k, None)
    return out


def format_pre(d: dict) -> str:
    bias = {"up": "⬆️ вверх", "down": "⬇️ вниз", "none": "неясно"}[d["bias"]]
    bits = []
    if d.get("taker") is not None: bits.append(f"тейкеры {d['taker'] * 100:.0f}% покупают")
    if d.get("ls") is not None: bits.append(f"аккаунтов в лонгах {d['ls'] * 100:.0f}%")
    if d.get("funding") is not None: bits.append(f"funding {d['funding']:+.3f}%")
    lines = [f"⏳ <b>НАКОПЛЕНИЕ · {d['symbol']}</b>",
             f"OI {d['oi']:+.1f}% за 15м · цена {d['px']:+.1f}% (тихо)",
             f"🧭 Уклон: <b>{bias}</b>" + (f" · {' · '.join(bits)}" if bits else ""),
             "⚠️ Предупреждение, не сигнал входа."]
    return "\n".join(lines)


def scan() -> List[Alert]:
    now = time.time()
    STATE["scans"] += 1
    STATE["first_ts"] = STATE["first_ts"] or now
    STATE["last_ts"] = now
    items = fetch_tickers()
    if items is None:
        STATE["last_error"] = "Bybit tickers olinmadi"
        return []
    STATE["last_error"] = ""
    uni = _update_history(items, now)
    cands = _prefilter(now, uni)
    STATE["universe"], STATE["candidates"] = len(uni), len(cands)
    try: PRE_QUEUE.extend(pre_scan(now, uni, {x[1] for x in cands}))
    except Exception: pass
    if not cands: return []

    room = C.PUMP_MAX_ALERTS_PER_HOUR - _sent_last_hour()
    if room <= 0: return []

    regime = "neutral"

    out: List[Alert] = []
    def one(item):
        _, sym, turn = item
        try:
            c = A.bybit_klines(sym, "1", win_len())
            if not c: return sym, None
            oi = _oi_change(sym, now)
            res = evaluate(sym, c, oi, regime, turn, tk=_TK.get(sym))
            if res["alert"]: res = _full_eval(sym, c, oi, regime, turn, res)
            return sym, res
        except Exception as e:
            logger.error(f"Skan xatosi {sym}: {type(e).__name__}: {e}")
            return sym, None

    with ThreadPoolExecutor(max_workers=max(1, C.PUMP_WORKERS)) as ex:
        results = list(ex.map(one, cands))
    rej_list: List[str] = []
    for sym, res in results:
        if not res: continue
        a = res["alert"]
        if not a:
            rej_list.append(f"{sym}: {res.get('reject') or '?'}")
            sh = res.get("shadow")
            if sh is not None and C.SHADOW_ENABLED and _shadow_room(sym, sh.side):
                SHADOW_QUEUE.append(sh)
            continue
        if _recent(sym, a.side, C.PUMP_COOLDOWN_SECONDS):
            rej_list.append(f"{sym}: cooldown {C.PUMP_COOLDOWN_SECONDS // 60} мин"); continue
        if _has_open(sym, a.side):
            rej_list.append(f"{sym}: уже есть открытая сделка"); continue
        if a.score < C.PUMP_OPP_MIN_SCORE and _recent_opposite(sym, a.side, C.PUMP_OPP_LOCK_SECONDS):
            rej_list.append(f"{sym}: противоположный сигнал недавно"); continue
        if _recent_sl(sym, a.side, C.PUMP_SL_COOLDOWN_SECONDS):
            rej_list.append(f"{sym}: недавний SL"); continue
        out.append(a)
    STATE["rejects"] = rej_list
    if rej_list:
        logger.info("Pump scan rejects: " + " | ".join(rej_list))
    STATE["last_dur"] = round(time.time() - now, 1)
    out.sort(key=lambda x: -x.score)
    out = out[:min(C.PUMP_MAX_ALERTS_PER_SCAN, room)]
    STATE["alerts"] += len(out)
    return out


def check(symbol: str) -> Optional[dict]:
    c = A.bybit_klines(symbol, "1", win_len())
    if not c: return None
    now = time.time()
    regime = "neutral"
    oi = _oi_change(symbol, now)
    with _DATA_LOCK: tk = dict(_TK.get(symbol) or {}) or None
    turn = (tk or {}).get("turn", 0.0)
    res = evaluate(symbol, c, oi, regime, turn, tk=tk)
    if res["alert"]: res = _full_eval(symbol, c, oi, regime, turn, res)
    return res


def _pct(a: Alert, v: float) -> str:
    return f"{(v - a.entry) / a.entry * 100:+.2f}%"


def grade_of(score: int):
    if score >= 80: return "A+", "#2ecc71"
    if score >= 70: return "A", "#2ecc71"
    if score >= 60: return "B", "#f5b942"
    if score >= 50: return "C", "#f08a4b"
    return "D", "#e5484d"


def format_alert(a: Alert) -> str:
    from engine.tg import p
    from engine.trail import bar
    up = a.kind == "PUMP"
    head = "🚀 PUMP" if up else "🩸 DUMP"
    fire = " 🔥" if a.score >= 80 else ""
    grade, _ = grade_of(a.score)
    exp_min = int(AB.cfg(up, "EXPIRE_CANDLES")) * 5
    risk = abs(a.entry - a.sl)
    long_ = a.side == "LONG"
    limit_px = a.entry + (0.5 * risk if long_ else -0.5 * risk)

    mv = f"📊 {a.ch5:+.1f}%/5м · {a.ch15:+.1f}%/15м · объём ×{a.vol_x:.1f}"
    bits = []
    if a.oi_chg is not None: bits.append(f"OI {a.oi_chg:+.1f}%")
    if a.ob_share is not None: bits.append(f"стакан {a.ob_share * 100:.0f}% за")
    if a.funding is not None and abs(a.funding) >= 0.05: bits.append(f"funding {a.funding:+.2f}%")
    if a.taker is not None: bits.append(f"тейкеры {a.taker * 100:.0f}%")
    if a.crowd is not None: bits.append(f"L/S {a.crowd * 100:.0f}% за")
    if a.liq_with >= C.PUMP_LIQ_MIN_USD: bits.append(f"ликв. ${a.liq_with / 1000:.0f}k")
    ctx = []
    if a.breakout: ctx.append(f"пробой {C.PUMP_BREAKOUT_HOURS}ч")
    tr = {"up": "↑", "down": "↓", "flat": "→"}.get(a.trend or "")
    if tr: ctx.append(f"тренд 1ч {tr}")

    lines = [
        f"{head} · <b>{a.symbol}</b>{fire}",
        f"{bar(a.score)} <b>{grade}</b> · {a.score}/100 · <b>{a.side}</b>",
        "",
        (f"🎯 LIMIT вход <code>{p(a.entry)}</code> (сейчас <code>{p(a.mkt)}</code>) — ждём откат"
         if a.limit else (f"🎯 Вход по рынку <code>{p(a.entry)}</code> — пробой паузы"
                          if a.setup == "flag" else f"🎯 Вход <code>{p(a.entry)}</code>")),
        f"🛑 SL <code>{p(a.sl)}</code> ({_pct(a, a.sl)})",
        f"✅ TP1 <code>{p(a.tp1)}</code> ({_pct(a, a.tp1)}) · TP2 <code>{p(a.tp2)}</code> ({_pct(a, a.tp2)})",
    ]
    if a.tp3:
        lines.append(f"🏆 TP3 <code>{p(a.tp3)}</code> ({_pct(a, a.tp3)}) · " +
                     ("40/30 + 30% «бегунок» (после TP3 SL тянем, не закрываем)" if C.PUMP_RUNNER
                      else "закрытие 40/30/30"))
    if C.PUMP_BE_AT_R > 0:
        be_px = a.entry + (C.PUMP_BE_AT_R * risk if long_ else -C.PUMP_BE_AT_R * risk)
        lines.append(f"🔒 При <code>{p(be_px)}</code> (+{C.PUMP_BE_AT_R:g}R) — SL в безубыток <code>{p(a.entry)}</code>")
    lines += ["", mv]
    if bits: lines.append("🧭 " + " · ".join(bits))
    if ctx: lines.append("🧱 " + " · ".join(ctx))
    if a.setup == "flag":
        pz_txt = "отскок" if not up else "пауза"
        lines.append(f"🧩 Флаг: {pz_txt} {a.pause_n} мин, {a.depth * 100:.0f}% импульса"
                     + (f" · граница {p(a.trig_lvl)}" if a.trig_lvl else ""))
    if a.day_chg is not None: lines.append(f"📅 За сутки {a.day_chg:+.0f}%")
    if getattr(a, "xex_line", ""): lines.append("🌐 " + a.xex_line)
    note = pre_note(a.symbol, a.side)
    if note: lines.append(note)
    chase = "выше" if long_ else "ниже"
    if a.limit:
        lines.append(f"⏳ Limit действует {C.PUMP_PB_WAIT_MIN} мин. Не заполнился или цена ушла к TP1 без отката — отмена (не гонитесь)")
        lines.append(f"⏱ после входа ~{exp_min} мин")
    else:
        lines.append(f"⏱ ~{exp_min} мин · не догонять {chase} <code>{p(limit_px)}</code>")
    lines.append("💡 Подсказки по SL/TP придут ответом на это сообщение")
    return "\n".join(lines)


def format_check(symbol: str, res: dict) -> str:
    m, a = res["m"], res["alert"]
    lines = [f"🔎 {symbol} — детектор pump/dump v11 (1m) · вход: {C.ENTRY_STYLE}\n"]
    if "ch5" in m:
        lines.append(f"Движение: {m['ch5']:+.2f}% / 5м, {m['ch15']:+.2f}% / 15м, {m.get('ch3', 0):+.2f}% / 3м"
                     f" (порог {m.get('side', '')}: {m.get('t5', 0):.2g}% / {m.get('t15', 0):.2g}%)")
    if "vol_x" in m: lines.append(f"Объём: x{m['vol_x']:.1f} (нужно x{m.get('vx_need', C.PUMP_VOL_X):g}), пик x{m['peak_x']:.1f}")
    if "ext" in m: lines.append(f"Ушла за 30 мин: {m['ext']:.1f}%")
    if "depth" in m: lines.append(f"Пауза: {m.get('pause_n', 0)} мин · откат внутри импульса {m['depth'] * 100:.0f}% · от пика сейчас {m.get('retr', 0) * 100:.0f}%")
    if m.get("trig_lvl"): lines.append(f"Граница паузы: {m['trig_lvl']:.6g} · убежало {m.get('chase', 0) * 100:.0f}% импульса")
    if m.get("breakout") is not None: lines.append("Пробой диапазона: " + ("да ✅" if m["breakout"] else "нет ❌"))
    if "cost_r" in m: lines.append(f"Риск {m['risk_pct']:.1f}% · издержки {m['cost_r']:.2f}R (макс. {C.PUMP_MAX_COST_R:.2f}R)")
    if m.get("trend"): lines.append(f"Тренд 1ч: {m['trend']}" + (", линия пробита ✅" if m.get("line_broken") else ""))
    if "move_atr" in m: lines.append(f"Движение в ATR: {m['move_atr']:.1f}×")
    if "spread" in m: lines.append(f"Спред: {m['spread']:.2f}% (макс. {C.PUMP_MAX_SPREAD_PCT:g}%)")
    if "pressure" in m: lines.append(f"Давление: {m['pressure']:+.2f}")
    if m.get("funding") is not None: lines.append(f"Funding: {m['funding']:+.3f}%")
    if m.get("day_chg") is not None: lines.append(f"За сутки: {m['day_chg']:+.1f}%")
    if m.get("ob_share") is not None: lines.append(f"Стакан за движение: {m['ob_share'] * 100:.0f}%")
    if "score" in m: lines.append(f"Скор: {m['score']}/100 (нужно {m.get('need', 0):g})")
    lines.append("")
    if a: lines.append(f"✅ Условия выполнены: {a.kind} ({a.side}). Сигнал отправился бы.")
    else: lines.append(f"❌ Не проходит: {res['reject']}")
    return "\n".join(lines)


def _aggregate_5m(c1: list) -> list:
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


def _bt_load(symbol: str, bars: Optional[int] = None):
    bars = bars or C.PUMP_BACKTEST_BARS
    c1 = A.bybit_klines_history(symbol, "1", bars)
    if len(c1) < 400: return None
    b5 = _aggregate_5m(c1)
    h1: list = A.bybit_klines_history(symbol, "60", len(c1) // 60 + 130) if C.PUMP_TREND_FILTER else []
    return c1, b5, h1


def _bt_sim(symbol: str, data, style: Optional[str] = None) -> dict:
    """Bir coin bo'yicha tarixiy sinov. Pump/dump har tomon o'z muddati va stale qoidasi bilan."""
    c1, b5, h1 = data
    st = style or str(getattr(C, "ENTRY_STYLE", "flag"))
    cool = max(1, C.PUMP_COOLDOWN_SECONDS // 60)
    trades: List[dict] = []
    missed = 0
    W = win_len()
    k, i, kh = 0, W - 1, 0
    while i < len(c1) - 1:
        w = c1[i - (W - 1):i + 1]
        res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0], style=st)
        if res["alert"]:
            while k < len(b5) and b5[k][0] + 300000 <= w[-1][0] + 60000: k += 1
            while kh < len(h1) and h1[kh][0] + 3600000 <= w[-1][0] + 60000: kh += 1
            # Backtestda OI/stakan/taker/xex yo'q — chegara BT_SCORE_SLACK ga past
            res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0],
                           c5=b5[max(0, k - 130):k], c1h=(h1[max(0, kh - 120):kh] if h1 else None),
                           style=st, bt=True, score_slack=C.PUMP_BT_SCORE_SLACK)
        a = res["alert"]
        if not a:
            i += 1
            continue
        long_ = a.side == "LONG"
        exp = int(AB.cfg(long_, "EXPIRE_CANDLES")) * 5
        stale_c = int(AB.cfg(long_, "STALE_CANDLES", 0))
        stale_mfe = float(AB.cfg(long_, "STALE_MIN_MFE_R", 0.25))
        start_j = i + 1
        if a.limit:
            filled_j = None
            for j in range(i + 1, min(len(c1), i + 1 + C.PUMP_PB_WAIT_MIN)):
                if (c1[j][3] <= a.entry) if long_ else (c1[j][2] >= a.entry):
                    filled_j = j
                    break
                if (c1[j][2] >= a.tp1) if long_ else (c1[j][3] <= a.tp1):
                    break
            if filled_j is None:
                missed += 1
                i += cool
                continue
            start_j = filled_j
        run_on = bool(a.tp3 and C.PUMP_RUNNER)
        end = min(len(c1), start_j + (C.PUMP_RUN_EXPIRE_CANDLES * 5 if run_on else exp))
        hit1, status, gross = False, None, None
        bt_risk, bt_mfe = abs(a.entry - a.sl), 0.0
        stale_min = stale_c * 5
        for j in range(start_j, end):
            armed = bool(C.PUMP_BE_AT_R > 0 and not hit1 and bt_mfe >= C.PUMP_BE_AT_R)
            prev_mfe = bt_mfe
            if j > start_j and bt_risk > 0:
                bt_mfe = max(bt_mfe, ((c1[j][2] - a.entry) if long_ else (a.entry - c1[j][3])) / bt_risk)
            if a.tp3:
                hit1, status, gross = sim.step3(a.side, a.entry, a.sl, a.tp1, a.tp2, a.tp3, 1.0, 2.0,
                                                a.rr3, int(hit1), c1[j][2], c1[j][3], armed,
                                                run_on, prev_mfe, float(C.PUMP_RUN_TRAIL_R),
                                                float(C.PUMP_TRAIL_EARLY_R))
            else:
                hit1, status, gross = sim.step(a.side, a.entry, a.sl, a.tp1, a.tp2, 1.0, 2.0,
                                               hit1, c1[j][2], c1[j][3], armed,
                                               float(C.PUMP_TRAIL_EARLY_R), prev_mfe)
            if status: break
            if run_on and (j - start_j + 1) >= exp and int(hit1) < 3:
                status = "expired"
                gross = sim.expire_gross3(a.side, a.entry, a.sl, 1.0, 2.0, int(hit1), c1[j][4])
                break
            if stale_c and (j - start_j + 1) >= stale_min and not hit1 and bt_mfe < stale_mfe:
                status, gross = "stale", sim.expire_gross(a.side, a.entry, a.sl, 1.0, False, c1[j][4])
                break
        if not status:
            if end - start_j < (C.PUMP_RUN_EXPIRE_CANDLES * 5 if run_on else exp): break
            status = "expired"
            gross = (sim.expire_gross3(a.side, a.entry, a.sl, 1.0, 2.0, int(hit1), c1[end - 1][4]) if a.tp3
                     else sim.expire_gross(a.side, a.entry, a.sl, 1.0, hit1, c1[end - 1][4]))
        cost = sim.cost_r(a.entry, a.sl, C.FEE_PCT, C.SLIPPAGE_PCT)
        trades.append({"side": a.side, "score": a.score, "status": status, "tp3": bool(a.tp3),
                       "gross": gross, "net": gross - cost, "cost": cost})
        i += cool
    return {"symbol": symbol, "bars": len(c1), "trades": trades, "missed": missed, "style": st}


def backtest(symbol: str, bars: Optional[int] = None, btc_hist: Optional[list] = None,
             style: Optional[str] = None) -> Optional[dict]:
    data = _bt_load(symbol, bars)
    if not data: return None
    return _bt_sim(symbol, data, style)


def why(symbol: str, bars: Optional[int] = None) -> Optional[dict]:
    import re
    bars = bars or C.PUMP_BACKTEST_BARS
    c1 = A.bybit_klines_history(symbol, "1", bars)
    if len(c1) < 400: return None
    b5 = _aggregate_5m(c1)
    h1: list = A.bybit_klines_history(symbol, "60", len(c1) // 60 + 130) if C.PUMP_TREND_FILTER else []
    stats: Dict[str, dict] = {}
    starts: Dict[str, dict] = {}
    passed, moving, episodes = 0, 0, 0
    quiet, ep_age = 99, 99
    top = {"ch": 0.0, "ts": 0}
    k = kh = 0
    W = win_len()
    for i in range(W - 1, len(c1) - 1):
        w = c1[i - (W - 1):i + 1]
        res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0])
        if res["alert"]:
            while k < len(b5) and b5[k][0] + 300000 <= w[-1][0] + 60000: k += 1
            while kh < len(h1) and h1[kh][0] + 3600000 <= w[-1][0] + 60000: kh += 1
            res = evaluate(symbol, w, None, "neutral", 0.0, now_ms=w[-1][0],
                           c5=b5[max(0, k - 130):k], c1h=(h1[max(0, kh - 120):kh] if h1 else None))
        m = res.get("m") or {}
        if "ch5" in m and max(abs(m["ch5"]), abs(m.get("ch15", 0))) > top["ch"]:
            top = {"ch": max(abs(m["ch5"]), abs(m.get("ch15", 0))), "ts": w[-1][0]}
        if res["alert"]:
            if quiet >= 15: episodes += 1; ep_age = 0
            quiet = 0
            ep_age += 1
            moving += 1
            passed += 1
            continue
        reason = res["reject"] or "?"
        if reason.startswith("движение ниже порога") or reason.startswith("недостаточно истории"): quiet += 1; continue
        if quiet >= 15: episodes += 1; ep_age = 0
        quiet = 0
        moving += 1
        key = re.sub(r"[-+]?\d+(?:[.,]\d+)?", "#", reason)
        d = stats.setdefault(key, {"n": 0, "ts": w[-1][0], "ex": reason})
        d["n"] += 1
        if ep_age < 8:
            ds = starts.setdefault(key, {"n": 0, "ts": w[-1][0], "ex": reason})
            ds["n"] += 1
        ep_age += 1
    return {"symbol": symbol, "bars": len(c1), "moving": moving, "passed": passed,
            "stats": sorted(stats.values(), key=lambda x: -x["n"]), "top": top,
            "episodes": episodes, "starts": sorted(starts.values(), key=lambda x: -x["n"])}


def format_why(r: dict) -> str:
    off = C.STATS_TZ_OFFSET * 3600
    def hm(ms): return time.strftime("%d.%m %H:%M", time.gmtime(ms / 1000 + off))
    lines = [f"🔬 {r['symbol']}: почему не было сигнала (~{r['bars'] / 1440:.1f} дн., 1m)", ""]
    if r["top"]["ts"]: lines.append(f"Макс. движение за 5м/15м: {r['top']['ch']:.1f}% (около {hm(r['top']['ts'])})")
    lines.append(f"Минут с движением выше порога: {r['moving']} · из них прошли все фильтры: {r['passed']}")
    if not r["stats"]:
        lines.append("\nОтказов по фильтрам нет.")
        return "\n".join(lines)
    if r.get("starts"):
        lines.append(f"\nВ НАЧАЛЕ движения (первые 8 мин, эпизодов: {r.get('episodes', 0)}) — что блокировало вход:")
        for d in r["starts"][:5]: lines.append(f"• ×{d['n']} — {d['ex']}\n   ({hm(d['ts'])})")
    lines.append("\nГлавные причины отказа за всё время (минут · первый пример):")
    for d in r["stats"][:6]: lines.append(f"• ×{d['n']} — {d['ex']}\n   ({hm(d['ts'])})")
    lines.append("\nНастройки: config.py (GitHub) → redeploy.")
    return "\n".join(lines)[:3800]


def backtest_many(symbols: List[str], style: Optional[str] = None) -> Optional[dict]:
    allt, per, ok = [], [], 0
    bars = 0
    miss_total = 0
    for sym in symbols:
        r = backtest(sym, style=style)
        if not r: continue
        ok += 1
        bars += r["bars"]
        allt.extend(r["trades"])
        miss_total += r.get("missed", 0)
        per.append((sym, len(r["trades"]), sum(t["net"] for t in r["trades"])))
    if not ok: return None
    out = summarize(allt, per, ok, bars)
    out["missed"] = miss_total
    out["style"] = style or str(getattr(C, "ENTRY_STYLE", "flag"))
    return out


def backtest_compare(symbols: List[str], styles=("flag", "limit", "market")) -> Optional[dict]:
    """Bir xil tarixiy ma'lumotda uchala kirish uslubini solishtiradi (ma'lumot bir marta yuklanadi)."""
    acc = {st: {"t": [], "per": [], "miss": 0} for st in styles}
    ok, bars = 0, 0
    for sym in symbols:
        data = _bt_load(sym)
        if not data: continue
        ok += 1
        bars += len(data[0])
        for st in styles:
            r = _bt_sim(sym, data, st)
            acc[st]["t"].extend(r["trades"])
            acc[st]["miss"] += r["missed"]
            acc[st]["per"].append((sym, len(r["trades"]), sum(t["net"] for t in r["trades"])))
    if not ok: return None
    out = {"symbols_ok": ok, "bars": bars, "styles": {}}
    for st in styles:
        r = summarize(acc[st]["t"], acc[st]["per"], ok, bars)
        r["missed"] = acc[st]["miss"]
        out["styles"][st] = r
    return out


def summarize(trades: List[dict], per: list, ok: int, bars: int) -> dict:
    n = len(trades)
    nets = [t["net"] for t in trades]
    gains, losses = sum(x for x in nets if x > 0), -sum(x for x in nets if x < 0)
    by_status: Dict[str, int] = {}
    for t in trades: by_status[t["status"]] = by_status.get(t["status"], 0) + 1
    by_side = {}
    for sd in ("LONG", "SHORT"):
        xs = [t["net"] for t in trades if t["side"] == sd]
        by_side[sd] = {"n": len(xs), "wins": sum(1 for x in xs if x > 0), "R": round(sum(xs), 2)}
    return {
        "symbols_ok": ok, "bars": bars, "trades": n,
        "wins": sum(1 for x in nets if x > 0),
        "winrate": round(sum(1 for x in nets if x > 0) / n * 100, 1) if n else 0,
        "total_R": round(sum(nets), 2),
        "gross_R": round(sum(t["gross"] for t in trades), 2),
        "cost_R": round(sum(t["cost"] for t in trades), 2),
        "avg_R": round(sum(nets) / n, 2) if n else 0,
        "pf": round(gains / losses, 2) if losses > 0 else None,
        "by_status": by_status, "by_side": by_side, "strong": sum(1 for t in trades if t.get("tp3")),
        "per_symbol": sorted(per, key=lambda x: -x[2]),
        "profitable_symbols": sum(1 for _, nn, r in per if nn and r > 0),
        "active_symbols": sum(1 for _, nn, _ in per if nn),
    }


def format_backtest(r: dict) -> str:
    days = r["bars"] / max(r["symbols_ok"], 1) / 60 / 24
    n = r["trades"]
    pf = r["pf"] if r["pf"] is not None else "—"
    bs = r["by_status"]
    sd = r.get("by_side", {})
    lines = [
        f"🧪 Pump/Dump бэктест ({r.get('style', C.ENTRY_STYLE)}), ~{days:.1f} дн., токенов: {r['symbols_ok']}", "",
        f"Сделок: {n}",
        f"Прибыльных: {r['wins']} ({r['winrate']}%)",
        f"Итого (после издержек): {r['total_R']:+.2f}R",
        f"До издержек: {r['gross_R']:+.2f}R | издержки: -{r['cost_R']:.2f}R",
        f"Среднее: {r['avg_R']:+.2f}R | Profit factor: {pf}",
    ]
    if sd:
        lines.append(f"LONG: {sd['LONG']['n']} сд · {sd['LONG']['R']:+.1f}R | SHORT: {sd['SHORT']['n']} сд · {sd['SHORT']['R']:+.1f}R")
    lines += [
        f"TP3: {bs.get('tp3', 0)} | TP3+трейл: {bs.get('run', 0)} | TP2: {bs.get('tp2', 0)} | TP1+TP2: {bs.get('lock', 0)} | "
        f"TP1+трейл: {bs.get('trail', 0)} | TP1+BE: {bs.get('be', 0)} | BE(0R): {bs.get('be0', 0)} | SL: {bs.get('sl', 0)} | по сроку: {bs.get('expired', 0)} | затух: {bs.get('stale', 0)}",
        f"Limit не исполнился (пропущено): {r.get('missed', 0)}",
        f"Сильных (с TP3): {r.get('strong', 0)}",
    ]
    if r["active_symbols"]:
        lines.append(f"Токенов в плюсе: {r['profitable_symbols']}/{r['active_symbols']}")
        top = r["per_symbol"]
        lines.append("Лучшие: " + ", ".join(f"{s_} {t:+.1f}R" for s_, nn, t in top[:3] if nn))
        lines.append("Худшие: " + ", ".join(f"{s_} {t:+.1f}R" for s_, nn, t in top[-3:][::-1] if nn))
    lines.append("\nℹ️ Бэктест без OI/стакана/тейкеров/других бирж — ориентир, не гарантия.")
    if n < 30:
        lines.append("⚠️ Меньше 30 сделок — статистически ненадёжно.")
    return "\n".join(lines)


def format_compare(r: dict) -> str:
    days = r["bars"] / max(r["symbols_ok"], 1) / 60 / 24
    lines = [f"🧪 Сравнение стилей входа · ~{days:.1f} дн. · токенов {r['symbols_ok']}", ""]
    names = {"flag": "flag (пауза→пробой)", "limit": "limit (откат 30%)", "market": "market (сразу)"}
    for st, x in r["styles"].items():
        pf = x["pf"] if x["pf"] is not None else "—"
        sd = x["by_side"]
        lines.append(f"<b>{names.get(st, st)}</b>\n"
                     f"  сделок {x['trades']} · WR {x['winrate']}% · {x['total_R']:+.1f}R · ср. {x['avg_R']:+.2f}R · PF {pf}\n"
                     f"  LONG {sd['LONG']['n']}/{sd['LONG']['R']:+.1f}R · SHORT {sd['SHORT']['n']}/{sd['SHORT']['R']:+.1f}R"
                     + (f" · limit пропущено {x['missed']}" if x.get("missed") else ""))
    lines.append("\nℹ️ Без OI/стакана/тейкеров/бирж. Выбирайте по большому числу сделок, не по одному прогону.")
    return "\n".join(lines)


import asyncio
from config import ADMIN_CHAT_IDS
from engine import tg
from engine.evaluator import evaluate_pending, evaluate_waiting, get_stats, record_signal

_lock = asyncio.Lock()


def _is_admin(update) -> bool:
    user = update.effective_user
    return user is not None and user.id in ADMIN_CHAT_IDS


async def _run(bot) -> int:
    async with _lock:
        alerts = await asyncio.to_thread(scan)
        if alerts and await asyncio.to_thread(_paused):
            STATE["rejects"] = list(STATE.get("rejects", [])) + [f"пауза после {C.PUMP_PAUSE_AFTER_SL} SL подряд ({len(alerts)} сигнал(ов) подавлено)"]
            logger.info("Pump paused after consecutive SL: %d alert(s) suppressed", len(alerts))
            alerts = []
        sent = 0
        for a in alerts:
            a.sent_ts = int(time.time())
            buf = None
            if C.PUMP_SEND_CHART:
                try:
                    from engine.pump_chart import generate_pump_chart
                    buf = await asyncio.to_thread(generate_pump_chart, a)
                except Exception:
                    pass
            a.candles = []
            delivered = await tg.broadcast(bot, ADMIN_CHAT_IDS, format_alert(a), buf, parse_mode="HTML",
                                           reply_markup=tg.live_markup(a.symbol, a.sent_ts),
                                           track=(a.symbol, TF, a.sent_ts))
            buf = None
            if not delivered: continue
            try: await asyncio.to_thread(record_signal, a, a.sent_ts)
            except Exception: pass
            mark_sent(a)
            from engine import features
            await asyncio.to_thread(features.record, a)
            sent += 1
        shadows, SHADOW_QUEUE[:] = list(SHADOW_QUEUE), []
        for sh in shadows[:3]:
            try:
                sh.tf = SHADOW_TF
                sh.candles = []
                sh.sent_ts = int(time.time())
                await asyncio.to_thread(record_signal, sh, sh.sent_ts)
                from engine import features as _ft
                await asyncio.to_thread(_ft.record, sh)
            except Exception as e:
                logger.warning(f"Soya signalni yozib bo'lmadi: {e}")
        pre, PRE_QUEUE[:] = list(PRE_QUEUE), []
        for d in pre:
            if not C.PUMP_PRE_STANDALONE or d["bias"] == "none": continue
            try: await tg.broadcast(bot, ADMIN_CHAT_IDS, format_pre(d), None, parse_mode="HTML")
            except Exception: pass
        if sent: gc.collect()
        return sent


async def _job_scan(context):
    if not C.USE_PUMP_DETECTOR or _lock.locked(): return
    try: await _run(context.bot)
    except Exception as e:
        STATE["last_error"] = str(e)[:120]
        logger.error(f"Pump skanerlashda xato: {e}")


def _progress_text(ev: dict) -> str:
    return tg.progress_text(ev, "pump")


async def _job_eval(context):
    events: list = []
    try:
        wres = await asyncio.to_thread(evaluate_waiting, A.bybit_klines, TF, C.PUMP_PB_WAIT_MIN)
    except Exception as e:
        logger.error(f"Limit kutishni baholashda xato: {e}")
        wres = {"filled": [], "missed": [], "closed": []}
    for f in wres["filled"]:
        await tg.notify(context.bot, ADMIN_CHAT_IDS,
                        f"✅ LIMIT исполнен · {f['symbol']} {f['side']}\nВход {tg.p(f['entry'])} — сигнал активен, SL/TP в силе",
                        f["symbol"], f.get("tf", TF), f.get("sent_ts"))
    for mm in wres["missed"]:
        why_ = "цена ушла к TP1 без отката" if mm.get("why") == "ran" else f"за {C.PUMP_PB_WAIT_MIN} мин откат не пришёл"
        await tg.notify(context.bot, ADMIN_CHAT_IDS,
                        f"⌛ ОТМЕНА · {mm['symbol']} {mm['side']}: {why_}. Не входите (в статистику не идёт)",
                        mm["symbol"], mm.get("tf", TF), mm.get("sent_ts"), unpin=True)
    for r in wres["closed"]:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, tg.result_text(r, "pump"),
                        r["symbol"], r.get("tf", TF), r.get("sent_ts"), unpin=True)
    try:
        closed = await asyncio.to_thread(
            evaluate_pending, A.bybit_klines, TF, EVAL_INTERVAL, C.PUMP_EXPIRE_CANDLES, events,
            C.PUMP_STALE_CANDLES, C.PUMP_STALE_MIN_MFE_R)
    except Exception as e:
        logger.error(f"Pump baholashda xato: {e}")
        return
    for ev in events:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, _progress_text(ev),
                        ev["symbol"], ev.get("tf", TF), ev.get("sent_ts"))
    for r in closed:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, tg.result_text(r, "pump"),
                        r["symbol"], r.get("tf", TF), r.get("sent_ts"), unpin=True)
    if C.SHADOW_ENABLED:
        try:      # soya signallar: xabarsiz, faqat statistika uchun
            await asyncio.to_thread(
                evaluate_pending, A.bybit_klines, SHADOW_TF, EVAL_INTERVAL, C.PUMP_EXPIRE_CANDLES, None,
                C.PUMP_STALE_CANDLES, C.PUMP_STALE_MIN_MFE_R)
        except Exception as e:
            logger.warning(f"Soya baholashda xato: {e}")
    try:
        from engine import trail
        tips = await asyncio.to_thread(trail.check_open, A.bybit_klines, TF, EVAL_INTERVAL)
    except Exception:
        tips = []
    for t in tips:
        await tg.notify(context.bot, ADMIN_CHAT_IDS, t["text"], t["symbol"], t["tf"], t["sent_ts"],
                        parse_mode="HTML")


async def cmd_pd_scan(update, context):
    if not _is_admin(update): return
    if _lock.locked():
        await update.message.reply_text("⏳ Скан уже идёт, подождите.")
        return
    warm = (time.time() - STATE["first_ts"]) / 60 if STATE["first_ts"] else 0
    await update.message.reply_text("🔍 Проверяю резкие движения (pump/dump)...")
    try: sent = await _run(context.bot)
    except Exception:
        await update.message.reply_text("❌ Ошибка при сканировании. Проверьте логи.")
        return
    text = (f"📊 Pump/Dump скан: монет в наблюдении {STATE['universe']}, "
            f"кандидатов {STATE['candidates']}, отправлено {sent}.")
    for r_ in STATE.get("rejects", [])[:10]:
        text += f"\n❌ {r_}"
    if warm < 5:
        text += ("\n⏳ История цен ещё копится (нужно ~5 мин после запуска; для порога 15м — ~15 мин).")
    if STATE["last_error"]: text += f"\n⚠️ {STATE['last_error']}"
    await update.message.reply_text(text)


async def cmd_pd_check(update, context):
    if not _is_admin(update): return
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
    if not _is_admin(update): return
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
        f"TP3: {bs.get('tp3', 0)} | TP3+трейл: {bs.get('run', 0)} | TP2: {bs.get('tp2', 0)} | TP1+TP2: {bs.get('lock', 0)} | "
        f"TP1+трейл: {bs.get('trail', 0)} | TP1+BE: {bs.get('be', 0)} | BE(0R): {bs.get('be0', 0)} | SL: {bs.get('sl', 0)} | Истёк срок: {bs.get('expired', 0)}"
        + (f" | Затух: {bs.get('stale', 0)}" if bs.get('stale') else "")
        + "\n\nПодробно: /pd_detail"
    )
    if st["total_closed"] < 30: text += "\n\n⚠️ Меньше 30 сделок — выводы делать рано."
    await update.message.reply_text(text)


async def cmd_pd_detail(update, context):
    if not _is_admin(update): return
    from engine.evaluator import breakdown_text
    text = await asyncio.to_thread(breakdown_text, TF)
    await update.message.reply_text(text)


_bt_lock = asyncio.Lock()


async def cmd_pd_backtest(update, context):
    """/pd_backtest [flag|limit|market] [SYMBOL]"""
    if not _is_admin(update): return
    if _bt_lock.locked():
        await update.message.reply_text("⏳ Бэктест уже идёт, подождите.")
        return
    args = [a_.lower() for a_ in (context.args or [])]
    style = None
    if args and args[0] in ("flag", "limit", "market"):
        style = args.pop(0)
    async with _bt_lock:
        if args:
            sym = args[0].upper()
            if not sym.endswith("USDT"): sym += "USDT"
            syms = [sym]
            await update.message.reply_text(f"🧪 {syms[0]}: бэктест pump/dump (до 1 мин)...")
        else:
            n = C.BACKTEST_TOP_N
            syms = await asyncio.to_thread(lambda: A.universe()[:n])
            await update.message.reply_text(
                f"🧪 Бэктест pump/dump по {len(syms)} токенам (~{C.PUMP_BACKTEST_BARS / 1440:.0f} дн.). "
                "Это займёт 1–3 минуты...")
        r = await asyncio.to_thread(backtest_many, syms, style)
    if not r:
        await update.message.reply_text("❌ Не удалось получить данные.")
        return
    await update.message.reply_text(format_backtest(r))


async def cmd_pd_cmp(update, context):
    """/pd_cmp — flag / limit / market uslublarini bir xil tarixda solishtirish."""
    if not _is_admin(update): return
    if _bt_lock.locked():
        await update.message.reply_text("⏳ Бэктест уже идёт, подождите.")
        return
    async with _bt_lock:
        n = C.BACKTEST_TOP_N
        syms = await asyncio.to_thread(lambda: A.universe()[:n])
        await update.message.reply_text(f"🧪 Сравниваю стили входа на {len(syms)} токенах (2–4 минуты)...")
        r = await asyncio.to_thread(backtest_compare, syms)
    if not r:
        await update.message.reply_text("❌ Не удалось получить данные.")
        return
    await update.message.reply_text(format_compare(r), parse_mode="HTML")


async def cmd_pd_shadow(update, context):
    if not _is_admin(update): return
    from engine.evaluator import shadow_text
    text = await asyncio.to_thread(shadow_text, TF, SHADOW_TF)
    await update.message.reply_text(text)


async def cmd_pd_why(update, context):
    if not _is_admin(update): return
    if not context.args:
        await update.message.reply_text("Использование: /pd_why EVAAUSDT")
        return
    if _bt_lock.locked():
        await update.message.reply_text("⏳ Бэктест уже идёт, подождите.")
        return
    sym = context.args[0].upper()
    if not sym.endswith("USDT"): sym += "USDT"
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
    st = {"flag": "FLAG (пауза → пробой, по рынку)", "limit": f"LIMIT-откат {C.PUMP_PB_FRAC * 100:g}%",
          "market": "по рынку сразу"}.get(str(C.ENTRY_STYLE), str(C.ENTRY_STYLE))
    return (
        f"🧬 Версия v11.0 · вход: {st} · TradFi: {'исключён' if C.EXCLUDE_TRADFI else 'включён'}\n"
        f"🚀 <b>PUMP</b> (LONG): скор ≥{C.PUMP_MIN_SCORE} · {C.PUMP_MOVE_5M_PCT:g}%/5м · {C.PUMP_MOVE_15M_PCT:g}%/15м · "
        f"{C.PUMP_MOVE_3M_PCT:g}%/3м · объём ×{C.PUMP_VOL_X:g}\n"
        f"🩸 <b>DUMP</b> (SHORT): скор ≥{C.DUMP_MIN_SCORE} · {C.DUMP_MOVE_5M_PCT:g}%/5м · {C.DUMP_MOVE_15M_PCT:g}%/15м · "
        f"{C.DUMP_MOVE_3M_PCT:g}%/3м · объём ×{C.DUMP_VOL_X:g} · срок {C.DUMP_EXPIRE_CANDLES * 5} мин\n"
        f"Детектор: {'вкл' if C.USE_PUMP_DETECTOR else 'выкл'} · оборот ≥{C.PUMP_MIN_TURNOVER_USDT / 1e6:g}M"
        f"{' · порог по размеру: да' if C.PUMP_SIZE_SCALE else ''} · тень-сигналы: {'да' if C.SHADOW_ENABLED else 'нет'}\n"
        f"Безубыток при +{C.PUMP_BE_AT_R:g}R · трейл после TP1: {C.PUMP_TRAIL_EARLY_R:g}R от пика\n"
        f"Скан {C.PUMP_SCAN_INTERVAL_SECONDS} с · cooldown {C.PUMP_COOLDOWN_SECONDS // 60} мин · "
        f"макс. {C.PUMP_MAX_ALERTS_PER_HOUR}/час · пауза после {C.PUMP_PAUSE_AFTER_SL} SL\n"
        f"Контекст: тейкеры+L/S {'да' if C.PUMP_USE_CTX else 'нет'} · ликвидации "
        f"{('онлайн' if _liq_on() else 'нет связи') if C.PUMP_USE_LIQ else 'выкл'} · "
        f"накопление (OI↑, цена тихо): {'да' if C.PUMP_PRE else 'нет'}\n"
        f"Подсказки SL/TP: {'да' if C.PUMP_TRAIL else 'нет'} · reply: {'да' if C.REPLY_TO_SIGNAL else 'нет'} · "
        f"закреп: {'да' if C.PIN_ACTIVE_SIGNALS else 'нет'}\n"
    )


async def cmd_pd_clear(update, context):
    """/pd_clear — статистика/история тозалаш. /pd_clear all yes  |  /pd_clear 7 yes (7 кундан эскилар)."""
    if not _is_admin(update): return
    args = [a.lower() for a in (context.args or [])]
    mode = args[0] if args else ""
    confirmed = len(args) > 1 and args[1] in ("yes", "ha", "ok")

    def _count():
        with db.tx() as conn:
            return conn.execute("SELECT COUNT(*) FROM signals WHERE tf=?", (TF,)).fetchone()[0]

    if mode not in ("all",) and not mode.isdigit():
        n = await asyncio.to_thread(_count)
        await update.message.reply_text(
            f"🗑 В базе сигналов: {n}\n\n"
            "Всё удалить: /pd_clear all yes\n"
            "Старше N дней (только закрытые): /pd_clear 7 yes")
        return
    if not confirmed:
        await update.message.reply_text(f"⚠️ Подтвердите: /pd_clear {mode} yes")
        return

    def _do():
        with db.tx() as conn:
            if mode == "all":
                for t in ("signal_msgs", "signal_feat"):
                    conn.execute(f"DELETE FROM {t} WHERE tf IN (?,?)", (TF, SHADOW_TF))
                conn.execute("DELETE FROM signals WHERE tf IN (?,?)", (TF, SHADOW_TF))
            else:
                cutoff = int(time.time()) - int(mode) * 86400
                for t in ("signal_msgs", "signal_feat"):
                    conn.execute(f"DELETE FROM {t} WHERE tf=? AND sent_ts<?", (TF, cutoff))
                conn.execute("DELETE FROM signals WHERE tf=? AND sent_ts<? AND status NOT IN ('open','wait')", (TF, cutoff))
        if mode == "all":
            _MEM_SENT.clear()
        return _count()
    try:
        left = await asyncio.to_thread(_do)
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка очистки: {type(e).__name__}: {str(e)[:150]}")
        return
    await update.message.reply_text(f"✅ Очищено. Осталось сигналов: {left}")


async def _job_cleanup(context):
    if not C.MSG_CLEANUP: return
    try: await tg.cleanup(context.bot)
    except Exception as e: logger.error(f"Chat tozalashda xato: {e}")


async def _log_incoming(update, context):
    """Admin yozgan buyruq/matnlar ham 24 soatdan keyin o'chsin."""
    try:
        m = update.effective_message
        if m and _is_admin(update):
            await asyncio.to_thread(tg.log_msg, m.chat_id, m.message_id)
    except Exception:
        pass


async def _del_later(context):
    chat_id, mid = context.job.data
    await tg.delete_ids(context.bot, chat_id, [mid])


async def cmd_pd_wipe(update, context):
    """/pd_wipe [N] yes — oxirgi N ta xabarni (botniki va sizniki) chatdan o'chiradi."""
    if not _is_admin(update): return
    args = [a.lower() for a in (context.args or [])]
    n = int(args[0]) if args and args[0].isdigit() else 500
    n = max(50, min(n, 3000))
    if "yes" not in args:
        await update.message.reply_text(
            f"🧹 Удалю последние ~{n} сообщений в этом чате (ваши и бота).\n"
            f"Подтвердите: /pd_wipe {n} yes\n"
            "Сообщения старше 48 ч Telegram удалить не даёт — их очистите вручную: "
            "меню чата → Очистить историю.")
        return
    chat_id = update.effective_chat.id
    probe = await context.bot.send_message(chat_id=chat_id, text="🧹 Чищу чат...")
    top = probe.message_id
    ids = list(range(top, max(0, top - n), -1))
    await tg.delete_ids(context.bot, chat_id, ids)

    def _drop():
        with db.tx() as conn:
            conn.execute("DELETE FROM bot_msgs WHERE chat_id=?", (chat_id,))
    try: await asyncio.to_thread(_drop)
    except Exception: pass
    done = await context.bot.send_message(chat_id=chat_id, text=f"✅ Проверено сообщений: {len(ids)}. Чат очищен.")
    context.job_queue.run_once(_del_later, 10, data=(chat_id, done.message_id))


def register(app):
    from telegram.ext import CommandHandler
    app.add_handler(CommandHandler("pd_scan", cmd_pd_scan))
    app.add_handler(CommandHandler("pd_check", cmd_pd_check))
    app.add_handler(CommandHandler("pd_stats", cmd_pd_stats))
    app.add_handler(CommandHandler("pd_detail", cmd_pd_detail))
    app.add_handler(CommandHandler("pd_backtest", cmd_pd_backtest))
    app.add_handler(CommandHandler("pd_why", cmd_pd_why))
    app.add_handler(CommandHandler("pd_cmp", cmd_pd_cmp))
    app.add_handler(CommandHandler("pd_shadow", cmd_pd_shadow))
    app.add_handler(CommandHandler("pd_clear", cmd_pd_clear))
    app.add_handler(CommandHandler("pd_wipe", cmd_pd_wipe))
    from telegram.ext import MessageHandler, filters
    tg.install_reply_logging()
    app.add_handler(MessageHandler(filters.ALL, _log_incoming), group=-1)
    app.job_queue.run_repeating(_job_cleanup, interval=1800, first=120, name="msg_cleanup")
    if not C.USE_PUMP_DETECTOR:
        logger.info("Pump detektori hozir o'chirilgan")
    interval = max(30, C.PUMP_SCAN_INTERVAL_SECONDS)
    first = interval - (time.time() % interval) + 5
    app.job_queue.run_repeating(_job_scan, interval=interval, first=first, name="pump_scan")
    app.job_queue.run_repeating(_job_eval, interval=300, first=90, name="pump_eval")
    logger.info(f"Pump detektori ishga tushdi: har {interval} s")
