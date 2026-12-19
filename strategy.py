"""PUMP (LONG) va DUMP (SHORT) - ikki alohida mantiq. Barcha foizlar % da."""
import config as C


def parse(kl):
    return [dict(o=float(k[1]), h=float(k[2]), l=float(k[3]), c=float(k[4]), qv=float(k[7]))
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

    base = [x["qv"] for x in c[-26:-6]]
    base_avg = sum(base) / len(base)
    if base_avg <= 0:
        return None
    vol_ratio = (sum(x["qv"] for x in c[-3:]) / 3) / base_avg

    move5 = (price / c[-5]["o"] - 1) * 100
    e20 = ema(closes[-30:], 20)
    ext = (price / e20 - 1) * 100
    r = rsi(closes)

    # oxirgi 2 shamni birlashtirib soya (wick) o'lchaymiz
    o2 = c[-2]["o"]
    h2 = max(c[-2]["h"], c[-1]["h"])
    l2 = min(c[-2]["l"], c[-1]["l"])
    rng = max(h2 - l2, 1e-12)

    res_hi = max(x["h"] for x in c[-30:-5])   # harakatdan oldingi qarshilik
    sup_lo = min(x["l"] for x in c[-30:-5])   # harakatdan oldingi qo'llab-quvvat

    if side == "PUMP":
        if not (C.PUMP_MOVE <= move5 <= C.PUMP_MAX):
            return None
        greens = sum(1 for x in c[-3:] if x["c"] > x["o"])
        hi5 = max(x["h"] for x in c[-5:])
        wick = (h2 - max(o2, price)) / rng            # yuqori soya
        brk = price > res_hi
        pullback = (hi5 / price - 1) * 100
        if not (vol_ratio >= C.VOL_RATIO and greens >= 2 and wick <= 0.45
                and brk and ext <= 9 and pullback <= 1.2):
            return None
        move = move5
        cand = greens
        max_move = C.PUMP_MAX
        raw_sl = (price - min(x["l"] for x in c[-3:])) / price * 100
        sl_pct = _clamp(raw_sl + 0.2, C.SL_MIN_L, C.SL_MAX_L)
        sl = price * (1 - sl_pct / 100)
        tps = [price * (1 + t / 100) for t in C.TPS_PUMP]
        tp_pct = list(C.TPS_PUMP)
    else:
        if not (-C.DUMP_MAX <= move5 <= -C.DUMP_MOVE):
            return None
        reds = sum(1 for x in c[-3:] if x["c"] < x["o"])
        lo5 = min(x["l"] for x in c[-5:])
        wick = (min(o2, price) - l2) / rng            # pastki soya (bounce belgisi)
        brk = price < sup_lo
        bounce = (price / lo5 - 1) * 100
        # DUMP: faqat tasdiqlangan pasayish davomiga kiramiz, tepaga qarshi emas
        if not (vol_ratio >= C.VOL_RATIO and reds >= 2 and wick <= 0.35
                and brk and ext >= -9 and price < e20 and bounce <= 1.2):
            return None
        move = -move5
        cand = reds
        max_move = C.DUMP_MAX
        raw_sl = (max(x["h"] for x in c[-3:]) - price) / price * 100
        sl_pct = _clamp(raw_sl + 0.2, C.SL_MIN_S, C.SL_MAX_S)
        sl = price * (1 + sl_pct / 100)
        tps = [price * (1 - t / 100) for t in C.TPS_DUMP]
        tp_pct = list(C.TPS_DUMP)

    # ---- Ball (0-100) ----
    score = 0.0
    score += min(move / 8.0, 1) * 25                 # harakat kuchi
    score += min(vol_ratio / 8.0, 1) * 25            # hajm
    score += cand / 3 * 15                           # ketma-ket shamlar
    score += (1 - wick / 0.45) * 10 if side == "PUMP" else (1 - wick / 0.35) * 10
    score += 10 if brk else 0                        # darajani buzish
    score += max(0.0, 1 - move / max_move) * 15      # yangilik (kech emas)
    score = round(_clamp(score, 0, 100), 1)

    return {
        "side": side, "score": score, "price": price, "move5": round(move5, 2),
        "vol_ratio": round(vol_ratio, 1), "rsi": round(r, 0), "ext": round(ext, 2),
        "breakout": brk, "streak": cand, "sl": sl, "sl_pct": round(sl_pct, 2),
        "tps": tps, "tp_pct": tp_pct,
    }
