"""Signal va stop mantiqi. Sham: [ts, o, h, l, c, v, turnover]."""

def ema(x, n):
    k = 2 / (n + 1); out = [x[0]]
    for v in x[1:]:
        out.append(out[-1] + k * (v - out[-1]))
    return out

def atr_pct(c, n=14):
    tr = [max(c[i][2]-c[i][3], abs(c[i][2]-c[i-1][4]), abs(c[i][3]-c[i-1][4])) for i in range(len(c)-n, len(c))]
    return sum(tr) / n / abs(c[-1][4]) * 100

def mirror(c):
    # SHORT = teskari grafikdagi LONG
    return [[k[0], -k[1], -k[3], -k[2], -k[4], k[5], k[6]] for k in c]

def trend(c):
    """(yo'nalish, davomiyligi shamda, zaiflashyaptimi)"""
    cl = [k[4] for k in c]; e20, e50, e200 = ema(cl, 20), ema(cl, 50), ema(cl, 200)
    d = 1 if e50[-1] > e200[-1] else -1
    age = 0
    for a, b in zip(reversed(e50), reversed(e200)):
        if (a - b) * d <= 0: break
        age += 1
    y = cl[-30:]; n = len(y); mx = (n-1)/2
    slope = sum((i-mx)*v for i, v in enumerate(y))   # trend chizig'i qiyaligi
    weak = (cl[-1]-e20[-1])*d < 0 or slope*d < 0
    return d, age, weak

def setup(k1, k5, k15, k60, k240, side):
    d = 1 if side == "LONG" else -1
    t1, t4 = trend(k60), trend(k240)
    if t1[0] != d or t4[0] != d or t1[2]:
        return None
    if d < 0:
        k1, k5, k15 = mirror(k1), mirror(k5), mirror(k15)
    w = k15[-24:]
    hi_i = max(range(len(w)), key=lambda i: w[i][2])
    if hi_i < 2: return None
    lo_i = min(range(hi_i), key=lambda i: w[i][3])
    hi, lo = w[hi_i][2], w[lo_i][3]
    impulse = (hi - lo) / abs(lo) * 100
    if impulse < max(1.5, 3 * atr_pct(k15)): return None
    after = [k for k in k5 if k[0] >= w[hi_i][0]]
    if len(after) < 3: return None
    pull = min(k[3] for k in after[-18:])
    depth = (hi - pull) / (hi - lo)
    price = k1[-1][4]
    if not 0.3 <= depth <= 0.65: return None          # qaytish kutiladi
    if price > lo + 0.8 * (hi - lo): return None      # cho'qqidan olmaymiz
    closes = [k[4] for k in k1]
    if not (price > k1[-2][2] and price > ema(closes, 9)[-1]): return None
    # moslashuvchan stop: soyalar uzun bo'lsa kengroq
    last = k5[-30:]
    rng = sum(k[2]-k[3] for k in last) or 1e-12
    wick = 1 - sum(abs(k[4]-k[1]) for k in last) / rng
    mult = 1.2 if wick > 0.55 else 0.6
    stop = (price - pull) / abs(price) * 100 + mult * atr_pct(k5)
    stop = max(stop, 0.9)
    if stop > 3.0: return None
    vol = sum(k[6] for k in k5[-6:]) / 6 / (sum(k[6] for k in k5[-48:-6]) / 42 + 1e-9)
    score = impulse / max(atr_pct(k15), 0.1) + min(vol, 3) * 2 + (2 if not t4[2] else 0) - stop
    return {"side": side, "score": round(score, 2), "stop_pct": round(stop, 2), "impulse": round(impulse, 2),
            "depth": round(depth, 2), "vol_ratio": round(vol, 2), "wick": round(wick, 2),
            "trend1h_age": t1[1], "trend4h_age": t4[1], "weak4h": t4[2]}

def lock_pct(peak):
    """Eng yuqori foyda (%) -> stop qulflaydigan foyda. None: boshlang'ich stop."""
    if peak < 0.7: return None
    if peak < 1.5 - 1e-9: return 0.15                  # zararsizlik
    return int((peak - 0.5) * 10 + 1e-6) / 10          # cho'qqidan 0.5% orqada
