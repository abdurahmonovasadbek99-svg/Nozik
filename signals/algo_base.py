"""
signals/algo_base.py  (v11.0)
Pump va Dump algoritmlari uchun UMUMIY hisob-kitoblar: impuls, pauza (flag), trigger, geometriya.
Yo'nalishga xos parametrlar config.py dan olinadi: PUMP_* (LONG) yoki DUMP_* (SHORT).
Hech qanday tarmoq/DB chaqiruvi yo'q — sof funksiyalar (sinash oson).
"""
from __future__ import annotations

import math
from typing import List, Optional

import config as C


def cfg(up: bool, name: str, default=None):
    """Yo'nalishga xos sozlama: DUMP_<name> (yoki PUMP_<name>); DUMP_ yo'q bo'lsa PUMP_ qiymati."""
    pref = "PUMP_" if up else "DUMP_"
    if hasattr(C, pref + name):
        return getattr(C, pref + name)
    return getattr(C, "PUMP_" + name, default)


def find_impulse(c: list, up: bool) -> Optional[dict]:
    """Oxirgi 15/8/5 ta shamdan toza impuls: LONG uchun eng past nuqta cho'qqidan OLDIN, SHORT uchun aksincha.
    Qaytaradi: start, peak, imp, pk (cho'qqi sham indeksi, c bo'yicha), st (boshlanish sham indeksi), n (impuls shamlari)."""
    L = len(c)
    for n_w in (15, 8, 5):
        if L < n_w:
            continue
        w = c[-n_w:]
        a_lo = min(range(n_w), key=lambda i: w[i][3])
        a_hi = max(range(n_w), key=lambda i: w[i][2])
        if (up and a_lo <= a_hi) or ((not up) and a_hi <= a_lo):
            base = L - n_w
            if up:
                start, peak = w[a_lo][3], w[a_hi][2]
                imp = peak - start
                pk, st = base + a_hi, base + a_lo
            else:
                start, peak = w[a_hi][2], w[a_lo][3]
                imp = start - peak
                pk, st = base + a_lo, base + a_hi
            if imp <= 0:
                continue
            return {"start": start, "peak": peak, "imp": imp, "pk": pk, "st": st,
                    "n": max(1, pk - st + 1), "win": n_w}
    return None


def pause_info(c: list, imp: dict, up: bool) -> dict:
    """Impuls cho'qqisidan KEYINGI harakat. c[-1] — shakllanayotgan sham (trigger shami)."""
    pk = imp["pk"]
    after = c[pk + 1:]
    closed = c[pk + 1:-1]
    out = {"n_after": len(after), "n_closed": len(closed), "closed": closed, "ext": None,
           "depth": 0.0, "rng": 0.0}
    if not after:
        return out
    if up:
        ext = min(x[3] for x in after)
        out["depth"] = (imp["peak"] - ext) / imp["imp"]
    else:
        ext = max(x[2] for x in after)
        out["depth"] = (ext - imp["peak"]) / imp["imp"]
    out["ext"] = ext
    if closed:
        out["rng"] = (max(x[2] for x in closed) - min(x[3] for x in closed)) / imp["imp"]
    return out


def flag_trigger(c: list, imp: dict, pz: dict, up: bool, price: float, trig_n: int) -> dict:
    """Pauza chegarasi sinishi. LONG: narx oxirgi trig_n ta yopilgan pauza shami cho'qqisidan yuqori VA joriy sham
    ochilishidan yuqori. SHORT: ko'zgudagi tarzda."""
    closed = pz["closed"]
    if len(closed) < max(1, trig_n):
        return {"ok": False, "lvl": None, "chase": 0.0}
    last = closed[-trig_n:]
    cur_open = c[-1][1]
    if up:
        lvl = max(x[2] for x in last)
        ok = price > lvl and price > cur_open
        chase = (price - lvl) / imp["imp"]
    else:
        lvl = min(x[3] for x in last)
        ok = price < lvl and price < cur_open
        chase = (lvl - price) / imp["imp"]
    return {"ok": ok, "lvl": lvl, "chase": max(0.0, chase)}


def atr14(c: list) -> float:
    n = min(14, len(c) - 1)
    if n < 1:
        return 0.0
    tot = 0.0
    for k in range(len(c) - n, len(c)):
        x, pc = c[k], c[k - 1][4]
        tot += max(x[2] - x[3], abs(x[2] - pc), abs(x[3] - pc))
    return tot / n


def vol_stats(c: list, base_v: float, imp: dict, pz: dict) -> dict:
    """Impuls va pauza hajmi (bazaviy hajmga nisbatan)."""
    seg = c[imp["st"]:imp["pk"] + 1]
    vs = sorted((x[5] for x in seg), reverse=True)
    top = vs[:3] if vs else [0.0]
    imp_vol = sum(top) / len(top)
    imp_vol_x = imp_vol / base_v if base_v > 0 else 0.0
    peak_x = (vs[0] / base_v) if (vs and base_v > 0) else 0.0
    mean_imp = (sum(x[5] for x in seg) / len(seg)) if seg else 0.0
    pause_vr = None
    cl = pz["closed"]
    if cl and mean_imp > 0:
        pause_vr = (sum(x[5] for x in cl) / len(cl)) / mean_imp
    return {"imp_vol_x": imp_vol_x, "peak_x": peak_x, "pause_vr": pause_vr}


def peak_wick(c: list, imp: dict, up: bool) -> float:
    """Cho'qqi shamidagi RAD ETISH soyasi ulushi (LONG: yuqori soya, SHORT: pastki soya)."""
    x = c[imp["pk"]]
    rng = x[2] - x[3]
    if rng <= 0:
        return 0.0
    w = (x[2] - max(x[1], x[4])) if up else (min(x[1], x[4]) - x[3])
    return max(0.0, w / rng)


def compression(c: list, imp: dict, atr_base: float) -> Optional[float]:
    """Impulsdan OLDINGI 30 sham ATR si / bazaviy ATR. <1 = siqilish (otilishdan oldingi tinchlik)."""
    s = imp["st"]
    pre = c[max(1, s - 30):s]
    if len(pre) < 10 or atr_base <= 0:
        return None
    trs = []
    for k in range(max(1, s - 30), s):
        x, pc = c[k], c[k - 1][4]
        trs.append(max(x[2] - x[3], abs(x[2] - pc), abs(x[3] - pc)))
    return (sum(trs) / len(trs)) / atr_base if trs else None


def stretch_1h(c1h: Optional[list], price: float, up: bool) -> Optional[float]:
    """Narxning 1s EMA20 dan uzoqligi (1s ATR birligida), harakat YO'NALISHIDA musbat."""
    if not c1h or len(c1h) < 30:
        return None
    c = c1h[-60:]
    k = 2.0 / 21
    e = c[0][4]
    for x in c[1:]:
        e = x[4] * k + e * (1 - k)
    trs = [max(x[2] - x[3], abs(x[2] - c[i][4]), abs(x[3] - c[i][4])) for i, x in enumerate(c[1:])]
    a = sum(trs[-14:]) / len(trs[-14:]) if trs else 0.0
    if a <= 0:
        return None
    d = (price - e) / a
    return d if up else -d


def geometry_flag(c: list, imp: dict, pz: dict, trig: dict, up: bool, price: float, atr: float) -> dict:
    """FLAG uslubi: bozor narxida kirish; SL — pauza ekstremumi orqasida (+ATR); risk chegaralari."""
    sgn = 1 if up else -1
    entry = price
    sl = pz["ext"] - sgn * cfg(up, "SL_ATR", 0.8) * atr
    risk = abs(entry - sl)
    risk_pct = risk / entry * 100 if entry > 0 else 0.0
    mn = cfg(up, "MIN_RISK_PCT", 2.0)
    if (entry - sl) * sgn <= 0:
        return {"err": "SL narx orqasida emas"}
    if risk_pct < mn:
        risk = entry * mn / 100
        sl = entry - sgn * risk
        risk_pct = mn
    return {"entry": entry, "sl": sl, "risk": risk, "risk_pct": risk_pct, "limit": False}


def geometry_legacy(imp: dict, up: bool, price: float, retr: float, atr: float, style: str) -> dict:
    """v9/v10: 'market' (hozirgi narx) yoki 'limit' (cho'qqidan PUMP_PB_FRAC orqaga qaytishda)."""
    sgn = 1 if up else -1
    peak, im = imp["peak"], imp["imp"]
    pb_on = style == "limit" and C.PUMP_PB_FRAC > 0
    limit, entry = False, price
    if pb_on and retr < C.PUMP_PB_FRAC:
        entry = peak - sgn * C.PUMP_PB_FRAC * im
        limit = True
    frac = C.PUMP_SL_IMP_FRAC if pb_on else C.PUMP_SL_IMP_FRAC_MKT
    sl = peak - sgn * (frac * im + cfg(up, "SL_ATR", 0.8) * atr)
    if (entry - sl) * sgn <= 0:
        return {"err": "импульс сломан (цена за уровнем SL)"}
    risk = abs(entry - sl)
    risk_pct = risk / entry * 100
    mn = cfg(up, "MIN_RISK_PCT", 2.0)
    if risk_pct < mn:
        risk = entry * mn / 100
        sl = entry - sgn * risk
        risk_pct = mn
    return {"entry": entry, "sl": sl, "risk": risk, "risk_pct": risk_pct, "limit": limit}
