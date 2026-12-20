"""PUMP (LONG) va DUMP (SHORT) - ikki alohida mantiq. Barcha foizlar % da.

Yangi: 1 daqiqalik shamlar hisobga olinadi - 2 ta 1m shamda impuls (erta kirish), hozirgi
shakllanayotgan shamning hajmi prognoz qilinadi, ball formulasi "kech" harakatni emas, "erta"ni mukofotlaydi."""
import time

import config as C
import exits


def parse(kl):
    return [dict(t=int(k[0]), o=float(k[1]), h=float(k[2]), l=float(k[3]), c=float(k[4]), qv=float(k[7]))
            for k in kl]


def ema(vals, n):
    a = 2 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * a + e * (1 - a)
    return e


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return 50.0
    g = l = 0.0
    for i in range(-n, 0):
        d = closes[i] - closes[i - 1]
        if d > 0:
            g += d
        else:
            l -= d
    if l == 0:
        return 100.0
    return 100 - 100 / (1 + g / l)


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def analyze(side, kl, price):
    """side: 'PUMP' yoki 'DUMP'. Signal bo'lsa dict, bo'lmasa None."""
    c = parse(kl)
    if len(c) < 30:
        return None
    closes = [x["c"] for x in c]

    # --- hajm: oxirgi (shakllanayotgan) shamning hajmi vaqtga qarab prognoz qilinadi ---
    base = [x["qv"] for x in c[-26:-6]]
    base_avg = sum(base) / len(base)
    if base_avg <= 0:
        return None
    frac = _clamp((time.time() * 1000 - c[-1]["t"]) / 60000.0, 0.25, 1.0)
    q = [x["qv"] for x in c]
    q[-1] = q[-1] / frac
    vol3 = (sum(q[-3:]) / 3) / base_avg                 # 3 sham o'rtachasi
    vol1 = max(q[-2], q[-1]) / base_avg                 # bitta 1m portlash
    vol_ratio = max(vol3, vol1 * 0.6)

    move5 = (price / c[-5]["o"] - 1) * 100              # 5 ta sham
    move2 = (price / c[-2]["o"] - 1) * 100              # 2 ta 1m sham (impuls)
    m1 = (price / c[-1]["o"] - 1) * 100                 # hozirgi sham
    e20 = ema(closes[-30:], 20)
    ext = (price / e20 - 1) * 100
    r = rsi(closes)

    o2 = c[-2]["o"]
    h2 = max(c[-2]["h"], c[-1]["h"])
    l2 = min(c[-2]["l"], c[-1]["l"])
    rng = max(h2 - l2, 1e-12)

    if side == "PUMP":
        mode_5m = move5 >= C.PUMP_MOVE
        if not (0.5 < move5 <= C.PUMP_MAX and (mode_5m or move2 >= C.IMP_MOVE)):
            return None
        res_hi = max(x["h"] for x in (c[-30:-5] if mode_5m else c[-30:-3]))
        greens = sum(1 for x in c[-3:] if x["c"] > x["o"])
        hi5 = max(x["h"] for x in c[-5:])
        wick = (h2 - max(o2, price)) / rng
        brk = price > res_hi
        pullback = (hi5 / price - 1) * 100
        shape_ok = greens >= 2 if mode_5m else greens >= 1
        if not (vol_ratio >= C.VOL_RATIO and shape_ok and m1 >= -0.15 and wick <= 0.5
                and brk and ext <= C.EXT_MAX and pullback <= 1.0):
            return None
        cand, max_move, wmax = greens, C.PUMP_MAX, 0.5
        raw_sl = (price - min(x["l"] for x in c[-3:])) / price * 100
        sl_pct = _clamp(raw_sl + 0.2, C.SL_MIN_L, C.SL_MAX_L)
        sl = price * (1 - sl_pct / 100)
        d = 1
        ext_pen = max(0.0, ext)
    else:
        mode_5m = move5 <= -C.DUMP_MOVE
        if not (-C.DUMP_MAX <= move5 < -0.5 and (mode_5m or move2 <= -C.IMP_MOVE)):
            return None
        sup_lo = min(x["l"] for x in (c[-30:-5] if mode_5m else c[-30:-3]))
        reds = sum(1 for x in c[-3:] if x["c"] < x["o"])
        lo5 = min(x["l"] for x in c[-5:])
        wick = (min(o2, price) - l2) / rng
        brk = price < sup_lo
        bounce = (price / lo5 - 1) * 100
        shape_ok = reds >= 2 if mode_5m else reds >= 1
        if not (vol_ratio >= C.VOL_RATIO and shape_ok and m1 <= 0.15 and wick <= 0.4
                and brk and ext >= -C.EXT_MAX and price < e20 and bounce <= 1.0):
            return None
        cand, max_move, wmax = reds, C.DUMP_MAX, 0.4
        raw_sl = (max(x["h"] for x in c[-3:]) - price) / price * 100
        sl_pct = _clamp(raw_sl + 0.2, C.SL_MIN_S, C.SL_MAX_S)
        sl = price * (1 + sl_pct / 100)
        d = -1
        ext_pen = max(0.0, -ext)

    move = abs(move5)
    pf = exits.PROFILES[exits.live_name()]
    tp_pct = list(pf["tps"])
    tps = [price * (1 + d * t / 100) for t in tp_pct]

    # ---- Ball (0-100): erta kirish mukofotlanadi, haddan tashqari uzoqlashgan harakat emas ----
    score = 0.0
    score += min(move / 4.0, 1) * 15                          # harakat (4% da to'yinadi)
    score += min(vol_ratio / 6.0, 1) * 20                     # hajm
    score += cand / 3 * 10                                    # ketma-ket shamlar
    score += (1 - wick / wmax) * 10                           # soya
    score += 15 if brk else 0                                 # darajani buzish
    score += max(0.0, 1 - move / max_move) * 25               # yangilik: qanchalik erta
    score += max(0.0, 1 - ext_pen / C.EXT_MAX) * 5            # EMA dan uzoqlik
    score = round(_clamp(score, 0, 100), 1)

    return {
        "side": side, "score": score, "price": price, "move5": round(move5, 2), "move2": round(move2, 2),
        "mode": "5m" if mode_5m else "1m", "wick": round(wick, 2),
        "vol_ratio": round(vol_ratio, 1), "rsi": round(r, 0), "ext": round(ext, 2),
        "breakout": brk, "streak": cand, "sl": sl, "sl_pct": round(sl_pct, 2),
        "tps": tps, "tp_pct": tp_pct,
    }
