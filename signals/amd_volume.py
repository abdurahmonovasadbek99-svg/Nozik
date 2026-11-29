"""
signals/amd_volume.py
AMD (Accumulation -> Manipulation -> Distribution) + MSS/FVG + Bybit/Binance hajm.
BARCHA taymfreymlar uchun YAGONA yadro: 15m (CFG) va 1h/4h/1d (signals/amd_swing.py
dagi PROFILES) shu moduldagi analyze/scan/backtest'dan foydalanadi.

Barcha funksiyalar sinxron. Async koddan: await asyncio.to_thread(scan, ...)
"""
from __future__ import annotations

import bisect
import logging
from concurrent.futures import ThreadPoolExecutor
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests

import config as C
from engine import sim
from engine.evaluator import recently_signaled

logger = logging.getLogger("nozik.amd")

# candle = (ts_ms, open, high, low, close, volume)
Candle = Tuple[int, float, float, float, float, float]

# 15m profil. Boshqa taymfreymlar profillari — signals/amd_swing.py
CFG = {
    "label": "15m",
    "tf": "15",              # Bybit interval
    "htf": "60",             # trend filtri taymfreymi
    "htf_label": "1h",
    "bn_tf": "15m",          # Binance interval
    "tf_hours": 0.25,
    "min_turnover": C.MIN_24H_TURNOVER_USDT,
    "max_turnover": C.MAX_24H_TURNOVER_USDT,
    "max_symbols": C.MAX_CANDIDATES_PER_SCAN,
    "range_n": 32,           # accumulation oynasi (shamlar)
    "base_n": 64,            # diapazondan oldingi baza hajm oynasi
    "min_range_pct": 0.8,
    "max_range_pct": C._f("AMD_MAX_RANGE_PCT", "7.0"),
    "tight_pct": 3.0,        # shundan tor diapazon = qo'shimcha ball
    "acc_vol_max": C._f("AMD_ACC_VOL_MAX", "1.1"),
    "sweep_min_pct": C._f("AMD_SWEEP_MIN_PCT", "0.10"),
    "sweep_max_width_frac": C.AMD_SWEEP_MAX_WIDTH_FRAC,
    "sweep_wick_min": C._f("AMD_SWEEP_WICK_MIN", "0.3"),
    "sweep_vol_min": C._f("AMD_SWEEP_VOL_MIN", "1.4"),
    "confirm_vol_min": C._f("AMD_CONFIRM_VOL_MIN", "1.1"),
    "confirm_body_min": C._f("AMD_CONFIRM_BODY_MIN", "0.45"),
    "max_risk_pct": C.MAX_RISK_PCT,
    "min_rr1": 0.5,
    "min_rr2": C._f("AMD_MIN_RR2", "1.2"),
    "min_score": C.ALERT_THRESHOLD,
    "cooldown_sec": C.ALERT_COOLDOWN_SECONDS,
    "expire_candles": C.EXPIRE_CANDLES,
    "max_chase_r": C.MAX_CHASE_R,
    "require_structure": C.REQUIRE_STRUCTURE,
    "fee_pct": C.FEE_PCT,
    "slip_pct": C.SLIPPAGE_PCT,
    "req_sleep": 0.12,
}

_MAJOR_LIST = {
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT", "TONUSDT", "LTCUSDT",
    "DOTUSDT", "BCHUSDT", "SUIUSDT",
}


def excluded(sym: str) -> bool:
    """v7.2: yirik coinlar endi standart bo'yicha skanerlanadi (INCLUDE_MAJORS=1).
    EXCLUDE_SYMBOLS har doim chiqarib tashlanadi. Qiymat jonli o'qiladi (/set INCLUDE_MAJORS off)."""
    if sym in C.EXCLUDE_SYMBOLS:
        return True
    return (not C.INCLUDE_MAJORS) and sym in _MAJOR_LIST


EXTRA_SCORE_MAX = 17   # 1h/trend (+7) va Binance hajmi (+10) beradigan maksimal qo'shimcha ball


@dataclass
class Signal:
    symbol: str
    side: str            # "LONG" | "SHORT"
    entry: float
    sl: float
    tp1: float
    tp2: float
    rr1: float
    rr2: float
    risk_pct: float
    score: int
    range_high: float
    range_low: float
    ts: int
    reasons: List[str] = field(default_factory=list)
    candles: list = field(default_factory=list, repr=False)
    tf: str = "15m"
    # --- chart / karta uchun qo'shimcha ma'lumot (candles bo'lagiga nisbatan indekslar) ---
    sweep_i: int = -1          # Manipulation (sweep) shamining indeksi
    range_i: int = 0           # Accumulation diapazoni boshlanish indeksi
    mss: bool = False
    fvg: bool = False
    bn_ok: Optional[bool] = None   # Binance hajm tasdig'i (None = ma'lumot yo'q)
    htf_ok: Optional[bool] = None  # yuqori taymfreym trendi mos keladimi
    acc_ratio: float = 0.0
    range_pct: float = 0.0
    sweep_x: float = 0.0
    confirm_x: float = 0.0
    ctx_line: str = ""         # v6.9: OI / funding / L/S / taker chiplari (kartada ko'rsatiladi)
    ctx_adj: int = 0           # v6.9: kontekst bergan ball tuzatishi
    trend: Optional[str] = None        # v7.3: HTF trend (up/down/flat)
    trend_line: Optional[float] = None # v7.3: HTF trend chizig'ining hozirgi darajasi
    line_broken: Optional[bool] = None # v7.3: chiziq buzilganmi


# ----------------------------------------------------------------- helpers
def _atr(c: List[Candle], n: int = 14) -> float:
    trs = []
    for i in range(1, len(c)):
        h, l, pc = c[i][2], c[i][3], c[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    t = trs[-n:]
    return sum(t) / len(t) if t else 0.0


def _ema(vals: List[float], n: int) -> float:
    k = 2 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def _structure(side: str, c: List[Candle], s: int, k: int) -> Tuple[bool, bool]:
    """Sweep (s) dan tasdiq (k) gacha: (MSS, FVG).
    MSS — tasdiq sham sweepdan keyingi oxirgi tuzilma chegarasini yopilish bilan buzdi.
    FVG — 3 ta sham orasida imbalance (gap) qoldi, tasdiq yo'nalishida."""
    kc = c[k][4]
    if side == "LONG":
        mss = kc > max(x[2] for x in c[s:k])
        fvg = any(c[i + 1][3] > c[i - 1][2] for i in range(max(s, 1), k))
    else:
        mss = kc < min(x[3] for x in c[s:k])
        fvg = any(c[i + 1][2] < c[i - 1][3] for i in range(max(s, 1), k))
    return mss, fvg


# ---------------------------------------------------------------- strategy
def analyze(symbol: str, c: List[Candle],
            h1: Optional[List[Candle]] = None,
            bn: Optional[List[Candle]] = None,
            min_score: Optional[int] = None,
            P: Optional[dict] = None,
            xv: Optional[dict] = None) -> Optional[Signal]:
    """c, h1, bn: faqat YOPILGAN shamlar, eskidan yangiga. P — profil (default 15m)."""
    P = P or CFG
    k = len(c) - 1
    thr = P["min_score"] if min_score is None else min_score
    best = None
    for P2 in _scales(P):
        if len(c) < P2["range_n"] + P2["base_n"] + 6:
            continue
        for s in range(k - 1, k - 1 - max(1, int(C.AMD_SWEEP_LOOKBACK)), -1):  # sweep tasdiqdan 1..N sham oldin
            sig = _try(symbol, c, s, k, h1, bn, P2, xv)
            if sig and sig.score >= thr and (best is None or sig.score > best.score):
                best = sig
    return best


def _scales(P: dict) -> List[dict]:
    """v7.3: diapazonni 1x/2x/3x oynada qidirish (keng konsolidatsiya). Kengroq oyna — kengroq ruxsat etilgan diapazon."""
    out = [P]
    if C.AMD_MULTI_SCALE:
        for mult, wmul, rmul in ((2, 1.6, 1.5), (3, 2.2, 2.0)):   # (oyna, diapazon kengligi, ruxsat etilgan risk)
            out.append({**P, "range_n": P["range_n"] * mult, "max_range_pct": P["max_range_pct"] * wmul,
                        "max_risk_pct": P["max_risk_pct"] * rmul})
    return out


def _rj(rej: Optional[list], stage: int, msg: str):
    """/amd_why uchun: rad sababini yozadi (stage qanchalik katta bo'lsa, setup shunchalik yaqin bo'lgan)."""
    if rej is not None:
        rej.append((stage, msg))
    return None


def _trend_line(h1: Optional[List[Candle]], price: float, up: bool) -> Optional[dict]:
    """v7.3: HTF trend chizig'i (lower highs / higher lows) — pump detektordagi bilan bir xil mantiq."""
    if not h1 or len(h1) < 55:
        return None
    try:
        from signals import pump_detector as PD
        return PD.trend_ctx(h1, price, up)
    except Exception as e:
        logger.debug(f"trend chizig'i xatosi: {e}")
        return None


def _try(symbol, c, s, k, h1, bn, P, xv=None, rej: Optional[list] = None) -> Optional[Signal]:
    w0 = s - P["range_n"]
    win = c[w0:s]
    base = c[w0 - P["base_n"]:w0]
    if w0 < P["base_n"] or len(win) < P["range_n"] or len(base) < P["base_n"]:
        return _rj(rej, 0, "недостаточно истории для окна накопления")

    # 1) ACCUMULATION: tor diapazon + past hajm
    rh = max(x[2] for x in win)
    rl = min(x[3] for x in win)
    mid = (rh + rl) / 2
    if mid <= 0:
        return None
    width = rh - rl
    wpct = width / mid * 100
    if not (P["min_range_pct"] <= wpct <= P["max_range_pct"]):
        return _rj(rej, 1, f"диапазон {wpct:.1f}% вне {P['min_range_pct']:g}–{P['max_range_pct']:g}% (окно {P['range_n']} св.)")
    base_vol = sum(x[5] for x in base) / len(base)
    if base_vol <= 0:
        return _rj(rej, 0, "нет базового объёма")
    acc_ratio = (sum(x[5] for x in win) / len(win)) / base_vol
    if acc_ratio > P["acc_vol_max"]:
        return _rj(rej, 2, f"накопление шумное: объём x{acc_ratio:.2f} > x{P['acc_vol_max']:g}")
    z = width * 0.2
    if sum(1 for x in win if x[2] >= rh - z) < 2 or sum(1 for x in win if x[3] <= rl + z) < 2:
        return _rj(rej, 3, "в диапазоне нет 2 касаний верха/низа")

    # 2) MANIPULATION: fitil diapazon chetini oladi, ichkariga yopiladi, hajm portlaydi
    o, hh, ll, cl, v = c[s][1], c[s][2], c[s][3], c[s][4], c[s][5]
    rng = hh - ll
    if rng <= 0:
        return None
    sv = v / base_vol
    if sv < P["sweep_vol_min"]:
        return _rj(rej, 4, f"объём sweep-свечи x{sv:.1f} < x{P['sweep_vol_min']:g}")
    side, wick = None, 0.0
    if (ll < rl * (1 - P["sweep_min_pct"] / 100) and cl >= rl
            and (rl - ll) <= width * P["sweep_max_width_frac"]):
        w = (min(o, cl) - ll) / rng
        if w >= P["sweep_wick_min"]:
            side, wick = "LONG", w
    if (side is None and hh > rh * (1 + P["sweep_min_pct"] / 100) and cl <= rh
            and (hh - rh) <= width * P["sweep_max_width_frac"]):
        w = (hh - max(o, cl)) / rng
        if w >= P["sweep_wick_min"]:
            side, wick = "SHORT", w
    if side is None:
        return _rj(rej, 5, "нет сноса края диапазона (тень/закрытие внутри/слишком глубокий снос)")

    # 3) DISTRIBUTION: diapazon o'rtasidan o'tuvchi kuchli sham + hajm
    ck = c[k]
    ko, kh, kl, kc, kv = ck[1], ck[2], ck[3], ck[4], ck[5]
    crng = kh - kl
    if crng <= 0:
        return None
    body = abs(kc - ko) / crng
    cvr = kv / base_vol
    if body < P["confirm_body_min"] or cvr < P["confirm_vol_min"]:
        return _rj(rej, 6, f"подтверждение слабое: тело {body:.2f} (≥{P['confirm_body_min']:g}) / объём x{cvr:.1f} (≥x{P['confirm_vol_min']:g})")
    atr = _atr(c[:k + 1])
    seg = c[s + 1:k + 1]
    if side == "LONG":
        if kc <= ko or kc <= mid:
            return _rj(rej, 7, "подтверждающая свеча не вернула цену выше середины диапазона")
        if any(x[4] < rl for x in seg):      # sweep bekor bo'lgan
            return _rj(rej, 7, "снос отменён: закрытие ниже диапазона после сноса")
        ext = min(x[3] for x in c[s:k + 1])
        entry, sl = kc, ext - 0.2 * atr
        tp1, tp2 = rh, rh + width
        if entry >= tp1:
            return _rj(rej, 8, "вход уже выше цели TP1")
    else:
        if kc >= ko or kc >= mid:
            return _rj(rej, 7, "подтверждающая свеча не вернула цену ниже середины диапазона")
        if any(x[4] > rh for x in seg):
            return _rj(rej, 7, "снос отменён: закрытие выше диапазона после сноса")
        ext = max(x[2] for x in c[s:k + 1])
        entry, sl = kc, ext + 0.2 * atr
        tp1, tp2 = rl, rl - width
        if entry <= tp1:
            return _rj(rej, 8, "вход уже ниже цели TP1")

    risk = abs(entry - sl)
    if risk <= 0:
        return _rj(rej, 8, "нулевой риск")
    risk_pct = risk / entry * 100
    if risk_pct > P["max_risk_pct"]:
        return _rj(rej, 9, f"риск {risk_pct:.1f}% > {P['max_risk_pct']:g}%")
    rr1 = abs(tp1 - entry) / risk
    rr2 = abs(tp2 - entry) / risk
    if rr1 < P["min_rr1"] or rr2 < P["min_rr2"]:
        return _rj(rej, 9, f"RR слабое: TP1 {rr1:.1f} / TP2 {rr2:.1f} (нужно ≥{P['min_rr1']:g} / ≥{P['min_rr2']:g})")

    # MSS / FVG
    mss, fvg = _structure(side, c, s, k)
    if P.get("require_structure") and not (mss or fvg):
        return _rj(rej, 10, "нет MSS/FVG (структура обязательна)")

    # ---- ball
    score = 50
    why = [
        f"Accumulation: диапазон {wpct:.1f}%, объём x{acc_ratio:.2f}",
        f"Manipulation: объём sweep x{sv:.1f}, тень {wick * 100:.0f}%",
        f"Distribution: объём подтверждения x{cvr:.1f}",
    ]
    score += 10 if sv >= 3 else 6 if sv >= 2.2 else 0
    score += 8 if cvr >= 2 else 4 if cvr >= 1.6 else 0
    score += 5 if wick >= 0.6 else 0
    score += 5 if wpct <= P["tight_pct"] else 0
    score += 5 if acc_ratio <= 0.7 else 0
    score += 5 if rr2 >= 2.2 else 0

    if mss or fvg:
        parts = [n for n, ok in (("MSS (слом структуры)", mss), ("FVG (имбаланс)", fvg)) if ok]
        score += 6 * (int(mss) + int(fvg))
        why.append("Structure: " + " + ".join(parts))
    else:
        score -= 6
        why.append("Structure: нет MSS/FVG")

    bn_ok = None
    n_b = P["base_n"]
    if xv:                                    # v7.2: Binance + OKX + Bitget + Gate hajm tasdig'i
        from engine import xex
        adj, bn_ok, txt = xex.score_votes(xv, side)
        score += adj
        if txt:
            why.append(txt)
    elif bn is None:
        why.append("Binance: данных нет — проверка пропущена")
    elif len(bn) >= n_b + 4:
        bbase = sum(x[5] for x in bn[-(n_b + 4):-4]) / n_b
        if bbase > 0:
            bratio = max(x[5] for x in bn[-4:]) / bbase
            up = bn[-1][4] > bn[-4][4]
            aligned = up if side == "LONG" else (not up)
            if bratio >= 1.5 and aligned:
                bn_ok = True
                score += 10
                why.append(f"Binance: объём подтвердил x{bratio:.1f}")
            elif bratio < 1.0 or not aligned:
                bn_ok = False
                score -= 8
                why.append("Binance: объём не подтвердил")

    htf_ok = None
    if h1 and len(h1) >= 25:
        closes = [x[4] for x in h1]
        e = _ema(closes[-60:], 21)
        htf_ok = (side == "LONG" and closes[-1] > e) or (side == "SHORT" and closes[-1] < e)
        if htf_ok:
            score += 7
            why.append(f"{P['htf_label']}: тренд совпадает с направлением")

    # v7.3: HTF trend chizig'i (lower highs / higher lows). LONG: pasayuvchi qarshilik, SHORT: o'suvchi qo'llab-quvvatlash.
    tr = tl = lb = None
    if C.AMD_TREND_LINE:
        tcx = _trend_line(h1, kc, side == "LONG")
        if tcx:
            tr, tl, lb = tcx["trend"], tcx["line"], tcx["broken"]
            bonus = float(C.AMD_TREND_BONUS)
            lname = "нисходящей" if side == "LONG" else "восходящей"
            lnom = "нисходящая" if side == "LONG" else "восходящая"
            if tl is not None and lb:
                score += bonus
                why.append(f"Линия тренда {P['htf_label']}: пробой {lname} линии ({tl:.6g})")
            elif tcx["against"]:
                if tl is not None and lb is False:
                    if C.AMD_TREND_BLOCK:
                        return _rj(rej, 10, f"против {P['htf_label']} тренда: {lnom} линия не пробита")
                    score -= bonus
                    why.append(f"Против {P['htf_label']} тренда, {lnom} линия {tl:.6g} не пробита")
                else:
                    score -= bonus / 2
                    why.append(f"Против {P['htf_label']} тренда (EMA20/50 {tcx['gap']:+.1f}%)")
            else:
                if tcx["trend"] != "flat":
                    score += bonus / 2
                    why.append(f"По {P['htf_label']} тренду (EMA20/50 {tcx['gap']:+.1f}%)")
                if tl is not None:
                    why.append(f"Линия тренда {P['htf_label']}: {tl:.6g} (ещё не пробита)" if lb is False
                               else f"Линия тренда {P['htf_label']}: {tl:.6g}")

    return Signal(symbol=symbol, side=side, entry=entry, sl=sl, tp1=tp1, tp2=tp2,
                  trend=tr, trend_line=tl, line_broken=lb,
                  rr1=rr1, rr2=rr2, risk_pct=risk_pct, score=max(0, min(int(round(score)), 100)),
                  range_high=rh, range_low=rl, ts=ck[0], reasons=why,
                  candles=c[max(0, k - 59):k + 1], tf=P["label"],
                  sweep_i=s - max(0, k - 59), range_i=max(0, w0 - max(0, k - 59)),
                  mss=bool(mss), fvg=bool(fvg), bn_ok=bn_ok, htf_ok=htf_ok,
                  acc_ratio=acc_ratio, range_pct=wpct, sweep_x=sv, confirm_x=cvr)


# -------------------------------------------------------------- data fetch
_S = requests.Session()
_adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=24)   # v7.0: parallel so'rovlar uchun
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


def binance_klines(symbol: str, interval: str, limit: int = 120) -> Optional[List[Candle]]:
    d = _get("https://fapi.binance.com/fapi/v1/klines",
             {"symbol": symbol, "interval": interval, "limit": limit})
    if not d or not isinstance(d, list):
        return None
    return [_row(r) for r in d]


def binance_klines_range(symbol: str, interval: str, start_ms: int, end_ms: int,
                         sleep: float = 0.12) -> List[Candle]:
    out: List[Candle] = []
    cur = start_ms
    while cur < end_ms:
        d = _get("https://fapi.binance.com/fapi/v1/klines",
                 {"symbol": symbol, "interval": interval, "startTime": cur,
                  "endTime": end_ms, "limit": 1500})
        if not d or not isinstance(d, list):
            break
        out.extend(_row(r) for r in d)
        if len(d) < 1500:
            break
        cur = int(d[-1][0]) + 1
        time.sleep(sleep)
    return out


# --- Binance symbol moslash: Bybit 'SHIB1000USDT' <-> Binance '1000SHIBUSDT' va h.k.
_BN = {"set": set(), "ts": 0.0}
_MULTS = ("", "1000", "10000", "100000", "1000000")
_MULT_RE = re.compile(r"(1(?:0{1,6}))?([A-Z]+?)(1(?:0{1,6}))?USDT")


def _bn_symbols() -> set:
    now = time.time()
    if now - _BN["ts"] < (6 * 3600 if _BN["set"] else 600):
        return _BN["set"]
    _BN["ts"] = now
    d = _get("https://fapi.binance.com/fapi/v1/exchangeInfo", {}, timeout=20)
    if isinstance(d, dict) and d.get("symbols"):
        _BN["set"] = {s["symbol"] for s in d["symbols"]
                      if s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING"}
    return _BN["set"]


def binance_symbol(sym: str) -> Optional[str]:
    """Bybit symbolning Binance Futures'dagi nomi. Topilmasa None.
    Binance ro'yxatini olib bo'lmasa (region bloki) — symbol o'zgarishsiz qaytadi."""
    syms = _bn_symbols()
    if not syms or sym in syms:
        return sym
    m = _MULT_RE.fullmatch(sym)
    if not m:
        return None
    core = m.group(2)
    for mult in _MULTS:
        for cand in (mult + core + "USDT", core + mult + "USDT"):
            if cand in syms:
                return cand
    return None


def _bn_closed(sym: str, P: dict, limit: int = 120) -> Optional[List[Candle]]:
    bs = binance_symbol(sym)
    if not bs:
        return None
    bn = binance_klines(bs, P["bn_tf"], limit)
    return bn[:-1] if bn else None


def last_price(symbol: str) -> Optional[float]:
    d = _get("https://api.bybit.com/v5/market/tickers", {"category": "linear", "symbol": symbol})
    try:
        return float(d["result"]["list"][0]["lastPrice"])
    except Exception:
        return None


def universe() -> List[str]:
    d = _get("https://api.bybit.com/v5/market/tickers", {"category": "linear"})
    if not d or d.get("retCode") != 0:
        _warn_once("universe", "Bybit tickers olinmadi — skaner bo'sh ro'yxat bilan ishlayapti")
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
        if CFG["min_turnover"] <= turn <= CFG["max_turnover"]:
            items.append((turn, sym))
    items.sort(reverse=True)
    return [s for _, s in items]


# -------------------------------------------------------------------- scan
LAST_SCAN = {"count": 0, "ts": 0, "skipped_stale": 0}
_DONE: Dict[str, int] = {}     # taymfreym -> tahlil qilingan oxirgi YOPILGAN sham ochilish vaqti


def _fresh(sig: Signal, P: dict) -> bool:
    """Signal kelgan paytdagi narx kirishdan ko'p ketib qolgan bo'lsa — o'tkazib yuboriladi."""
    px = last_price(sig.symbol)
    if px is None:
        return True                      # tekshirib bo'lmadi — signalni yo'qotmaymiz
    risk = abs(sig.entry - sig.sl)
    prog = (px - sig.entry) / risk if sig.side == "LONG" else (sig.entry - px) / risk
    if prog > P["max_chase_r"]:
        logger.info(f"{sig.symbol} [{sig.tf}]: narx kirishdan {prog:.2f}R ketib qolgan — o'tkazildi")
        return False
    if prog <= -1:
        logger.info(f"{sig.symbol} [{sig.tf}]: narx SL'dan o'tib ketgan — o'tkazildi")
        return False
    return True


def _scan_one(sym: str, P: dict):
    """Bitta coin: (ma'lumot olindimi, Signal|None, eskirgan-mi). Xato butun skanni to'xtatmaydi."""
    try:
        c = bybit_klines(sym, P["tf"], min(1000, max(200, int(C.AMD_HISTORY_BARS))))   # v7.3: 200 -> 500
        time.sleep(P["req_sleep"])
        if not c:
            return False, None, False
        c = c[:-1]  # hali shakllanayotgan shamni olib tashlaymiz
        # 1-bosqich: arzon filtr; 2-bosqich: trend + boshqa birjalar hajmi bilan tasdiq
        if not analyze(sym, c, min_score=P["min_score"] - EXTRA_SCORE_MAX, P=P):
            return True, None, False
        h1 = bybit_klines(sym, P["htf"], 150)      # v7.3: trend chizig'i uchun >=55, ko'proq tarix (150)
        h1 = h1[:-1] if h1 else None
        xv = None
        if C.AMD_XEX_VOLUME and C.XEX_ENABLED:          # v7.2: faqat 1-bosqichdan o'tganlar uchun (kam)
            try:
                from engine import xex
                xv = xex.volume_raw(sym, P["bn_tf"], P["base_n"]) or None
            except Exception as e:
                logger.debug(f"{sym}: xex hajm xatosi: {e}")
                xv = None
        bn = None if xv else _bn_closed(sym, P)         # xex javob bermasa — eski Binance-only tekshiruv
        sig = analyze(sym, c, h1, bn, P=P, xv=xv)
        if not sig:
            return True, None, False
        if not _fresh(sig, P):
            return True, None, True
        return True, sig, False
    except Exception as e:
        logger.warning(f"{sym} [{P.get('label')}] skan xatosi: {e}")
        return False, None, False


def scan(P: Optional[dict] = None, max_symbols: Optional[int] = None,
         force: bool = False) -> List[Signal]:
    """P — profil (default 15m). force=False bo'lsa, bir xil yopilgan sham qayta
    skanerlanmaydi (5 daqiqalik skanerlar 15m shamni 3 marta bekorga tekshirmasin)."""
    P = P or CFG
    now = time.time()
    L = sim.tf_ms(P["tf"])
    expected = int(now * 1000) // L * L - L
    if not force and _DONE.get(P["label"]) == expected:
        return []

    t0 = time.time()
    syms = universe()[:max_symbols or P["max_symbols"]]
    LAST_SCAN.update(count=len(syms), ts=int(now), skipped_stale=0)
    out: List[Signal] = []
    ok = 0
    todo: List[str] = []
    for sym in syms:                                  # cooldown tekshiruvi (DB) — ketma-ket, tez
        if recently_signaled(sym, P["label"], P["cooldown_sec"]):
            ok += 1
        else:
            todo.append(sym)

    # v7.0: tarmoq so'rovlari parallel (oldin ketma-ket edi: ~400 coin x ~0.3 s)
    with ThreadPoolExecutor(max_workers=max(1, C.SCAN_WORKERS)) as ex:
        for good, sig, stale in ex.map(lambda sy: _scan_one(sy, P), todo):
            if good:
                ok += 1
            if stale:
                LAST_SCAN["skipped_stale"] += 1
            if sig:
                out.append(sig)
    if syms and ok >= 0.9 * len(syms):
        _DONE[P["label"]] = expected      # katta xato bo'lsa — keyingi skanerda qayta uriniladi
    LAST_SCAN["dur"] = round(time.time() - t0, 1)
    LAST_SCAN["tf"] = P["label"]
    out.sort(key=lambda s: -s.score)
    return out


# ---------------------------------------------------------------- backtest
def backtest(symbol: str, P: Optional[dict] = None, bars: Optional[int] = None) -> Optional[dict]:
    """JONLI logika bilan bir xil: trend (htf) va Binance hajmi tarixiy ma'lumotdan
    vaqt bo'yicha to'g'ri joylashtiriladi (kelajakka qarash yo'q), to'liq ball
    chegarasi qo'llanadi, komissiya + slippage ayriladi."""
    P = P or CFG
    bars = bars or C.BACKTEST_BARS
    L, Lh, Lb = sim.tf_ms(P["tf"]), sim.tf_ms(P["htf"]), sim.bn_ms(P["bn_tf"])
    c = bybit_klines_history(symbol, P["tf"], bars + 1, P["req_sleep"])
    need = P["range_n"] + P["base_n"] + 20
    if len(c) < need + 30:
        return None
    c = c[:-1]
    n_h = min(int(len(c) * L / Lh) + 100, 3000)
    h_all = bybit_klines_history(symbol, P["htf"], n_h, P["req_sleep"])
    bs = binance_symbol(symbol)
    b_all = (binance_klines_range(bs, P["bn_tf"], c[0][0] - Lb * (P["base_n"] + 10),
                                  c[-1][0] + L, P["req_sleep"]) if bs else [])
    h_close = [x[0] + Lh for x in h_all]     # har htf shamning YOPILISH vaqti
    b_close = [x[0] + Lb for x in b_all]

    cd_candles = max(1, -(-P["cooldown_sec"] // (L // 1000)))
    expire = P["expire_candles"]
    gross_l: List[float] = []
    net_l: List[float] = []
    i = need
    while i < len(c) - 1:
        t_close = c[i][0] + L
        hj = bisect.bisect_right(h_close, t_close)
        bj = bisect.bisect_right(b_close, t_close)
        sig = analyze(symbol, c[max(0, i + 1 - 300):i + 1],
                      h_all[max(0, hj - 80):hj] or None,
                      b_all[max(0, bj - 120):bj] if b_all else None, P=P)
        if not sig:
            i += 1
            continue
        hit1, status, gross, exit_j = False, None, None, None
        for j in range(i + 1, min(i + 1 + expire, len(c))):
            hit1, status, gross = sim.step(sig.side, sig.entry, sig.sl, sig.tp1, sig.tp2,
                                           sig.rr1, sig.rr2, hit1, c[j][2], c[j][3])
            if status:
                exit_j = j
                break
            if j - i >= expire:
                status, exit_j = "expired", j
                gross = sim.expire_gross(sig.side, sig.entry, sig.sl, sig.rr1, hit1, c[j][4])
                break
        if status is None:
            break                       # ma'lumot tugadi, savdo yakunlanmagan — hisobga olinmaydi
        gross_l.append(gross)
        net_l.append(gross - sim.cost_r(sig.entry, sig.sl, P["fee_pct"], P["slip_pct"]))
        i = max(exit_j + 1, i + cd_candles)
    return _bt_summary(symbol, P["label"], len(c), gross_l, net_l)


def _bt_summary(symbol: str, tf: str, nbars: int, gross: List[float], net: List[float]) -> dict:
    n = len(net)
    wins = sum(1 for r in net if r > 0)
    gains = sum(r for r in net if r > 0)
    losses = -sum(r for r in net if r < 0)
    return {
        "symbol": symbol, "tf": tf, "bars": nbars, "trades": n, "wins": wins,
        "winrate": round(wins / n * 100, 1) if n else 0.0,
        "avg_R": round(sum(net) / n, 2) if n else 0.0,
        "total_R": round(sum(net), 2),
        "gross_total_R": round(sum(gross), 2),
        "cost_total_R": round(sum(gross) - sum(net), 2),
        "pf": round(gains / losses, 2) if losses > 0 else None,
        "_net": net, "_gross": gross,
    }


def backtest_many(symbols: List[str], P: Optional[dict] = None,
                  bars: Optional[int] = None) -> Optional[dict]:
    """Bir nechta token bo'yicha jamlangan backtest (bitta tokenda savdo juda kam)."""
    P = P or CFG
    net_all: List[float] = []
    gross_all: List[float] = []
    per = []
    for sym in symbols:
        r = backtest(sym, P, bars)
        if not r:
            continue
        per.append(r)
        net_all += r["_net"]
        gross_all += r["_gross"]
    if not per:
        return None
    out = _bt_summary(f"{len(per)} токенов", P["label"], sum(r["bars"] for r in per),
                      gross_all, net_all)
    out["symbols_ok"] = len(per)
    out["symbols_profitable"] = sum(1 for r in per if r["total_R"] > 0)
    out["per_symbol"] = sorted(((r["symbol"], r["trades"], r["total_R"]) for r in per),
                               key=lambda x: -x[2])
    return out


# ------------------------------------------------------------ single check
def state(c: List[Candle], P: Optional[dict] = None) -> Optional[dict]:
    """Oxirgi yopilgan shamlar bo'yicha Accumulation holati (/check uchun)."""
    P = P or CFG
    if len(c) < P["range_n"] + P["base_n"] + 1:
        return None
    win = c[-P["range_n"]:]
    base = c[-(P["range_n"] + P["base_n"]):-P["range_n"]]
    rh = max(x[2] for x in win)
    rl = min(x[3] for x in win)
    mid = (rh + rl) / 2
    base_vol = sum(x[5] for x in base) / len(base)
    if mid <= 0 or base_vol <= 0:
        return None
    wpct = (rh - rl) / mid * 100
    acc = (sum(x[5] for x in win) / len(win)) / base_vol
    return {
        "range_high": rh, "range_low": rl, "range_pct": wpct,
        "acc_ratio": acc, "last_vol_x": c[-1][5] / base_vol, "price": c[-1][4],
        "tight": P["min_range_pct"] <= wpct <= P["max_range_pct"],
        "quiet": acc <= P["acc_vol_max"],
    }


def check(symbol: str, P: Optional[dict] = None) -> Optional[dict]:
    """Bitta token: AMD signal (ball chegarasi e'tiborsiz) + diapazon holati."""
    P = P or CFG
    c = bybit_klines(symbol, P["tf"], 200)
    if not c:
        return None
    c = c[:-1]
    h1 = bybit_klines(symbol, P["htf"], 80)
    h1 = h1[:-1] if h1 else None
    bn = _bn_closed(symbol, P)
    return {
        "symbol": symbol,
        "signal": analyze(symbol, c, h1, bn, min_score=0, P=P),
        "state": state(c, P),
        "candles": c[-60:],
    }


# ------------------------------------------------------------ v7.3: nega signal yo'q?
def why(symbol: str, P: Optional[dict] = None, bars: int = 1000, steps: int = 500,
        c: Optional[List[Candle]] = None) -> Optional[dict]:
    """/amd_why: oxirgi `steps` ta YOPILGAN shamda AMD nega signal bermaganini sanaydi.
    Har sham uchun barcha masshtab (1x/2x/3x) va sweep o'rinlari sinab ko'riladi; eng uzoqqa borgan rad sababi hisoblanadi
    (qaysi shart setapni to'xtatgani). HTF trend/Binance ballari kiritilmaydi — faqat 1-bosqich shartlari va skor.
    `c` — tayyor shamlar (test uchun); aks holda Bybit tarixi olinadi."""
    import re
    P = P or CFG
    if c is None:
        c = bybit_klines_history(symbol, P["tf"], bars)
        c = c[:-1] if c else c                      # shakllanayotgan shamni olib tashlaymiz
    if not c or len(c) < P["range_n"] + P["base_n"] + 10:
        return None
    thr = P["min_score"]
    L = max(1, int(C.AMD_SWEEP_LOOKBACK))
    stats: Dict[str, dict] = {}
    passed = low = 0
    first = max(P["range_n"] + P["base_n"] + 8, len(c) - steps)
    checked = 0
    for k in range(first, len(c)):
        w = c[max(0, k - 400):k + 1]
        kk = len(w) - 1
        best_stage, best_msg, best_sig = -1, None, None
        for P2 in _scales(P):
            if len(w) < P2["range_n"] + P2["base_n"] + 6:
                continue
            for s in range(kk - 1, kk - 1 - L, -1):
                rej: list = []
                sig = _try(symbol, w, s, kk, None, None, P2, None, rej)
                if sig:
                    if best_sig is None or sig.score > best_sig.score:
                        best_sig = sig
                else:
                    for st, msg in rej:
                        if st > best_stage:
                            best_stage, best_msg = st, msg
        checked += 1
        if best_sig is not None:
            if best_sig.score >= thr:
                passed += 1
                continue
            low += 1
            reason = f"скор {best_sig.score} < {thr} (сетап найден, не хватило баллов)"
        else:
            reason = best_msg or "нет данных"
        key = re.sub(r"[-+]?\d+(?:[.,]\d+)?", "#", reason)
        d = stats.setdefault(key, {"n": 0, "ts": w[-1][0], "ex": reason})
        d["n"] += 1
    return {"symbol": symbol, "tf": P["label"], "checked": checked, "passed": passed, "low_score": low,
            "stats": sorted(stats.values(), key=lambda x: -x["n"]), "bars": len(c)}


def format_why(r: dict) -> str:
    off = C.STATS_TZ_OFFSET * 3600

    def hm(ms):
        return time.strftime("%d.%m %H:%M", time.gmtime(ms / 1000 + off))
    lines = [f"🔬 {r['symbol']} [{r['tf']}]: почему не было AMD-сигнала",
             f"Проверено свечей: {r['checked']} (история {r['bars']}) · сигнал прошёл порог: {r['passed']}", ""]
    if not r["stats"]:
        lines.append("Отказов нет — все проверенные свечи дали сигнал.")
        return "\n".join(lines)
    lines.append("На каком шаге setup останавливался (свечей · первый пример):")
    for d in r["stats"][:8]:
        lines.append(f"• ×{d['n']} — {d['ex']}\n   ({hm(d['ts'])})")
    lines.append("\nПороги: /params → «AMD: фильтры». «Широкие диапазоны» и «Сноса назад» расширяют поиск.")
    return "\n".join(lines)[:3800]
