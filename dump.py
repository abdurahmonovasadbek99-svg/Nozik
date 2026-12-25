"""DUMP (SHORT) moduli: keskin tushish -> zaif qaytish -> yana tushishda kirish."""
from strategy import ema, atr_pct, trend

def rsi(cl, n=14):
    up = dn = 0.0
    for i in range(1, len(cl)):
        ch = cl[i] - cl[i-1]
        up = (up*(n-1) + max(ch, 0)) / n
        dn = (dn*(n-1) + max(-ch, 0)) / n
    return 100 - 100 / (1 + up / (dn or 1e-12))

def setup(k1, k5, k15, k60, k240, funding, btc15):
    t1, t4 = trend(k60), trend(k240)
    # dump 4h trend burilishidan oldin boshlanadi: 4h pasayishda yoki zaiflashgan bo'lsin
    if t1[0] != -1 or (t4[0] == 1 and not t4[2]): return None
    if funding < -0.0005: return None                      # short-squeeze xavfi
    if (btc15[-1][4] / btc15[-5][4] - 1) * 100 > 0.6: return None   # BTC 1 soatda keskin o'syapti
    w = k15[-16:]
    lo_i = min(range(len(w)), key=lambda i: w[i][3])
    if lo_i < 1: return None
    hi_i = max(range(lo_i), key=lambda i: w[i][2])
    hi, lo = w[hi_i][2], w[lo_i][3]
    impulse = (hi - lo) / hi * 100
    if impulse < max(2.0, 3 * atr_pct(k15)): return None
    drop = w[hi_i:lo_i+1]
    before = k15[-64:-16]
    vol = (sum(k[6] for k in drop)/len(drop)) / (sum(k[6] for k in before)/len(before) + 1e-9)
    if vol < 1.5: return None                              # hajmsiz tushishga ishonmaymiz
    low_bar = min((k for k in k5 if k[0] >= w[lo_i][0]), key=lambda k: k[3], default=None)
    if not low_bar: return None
    bounce = [k for k in k5 if k[0] > low_bar[0]]
    if len(bounce) < 2: return None
    top = max(k[2] for k in bounce)
    depth = (top - lo) / (hi - lo)
    price = k1[-1][4]
    if not 0.2 <= depth <= 0.5: return None                # qaytish kutiladi, kuchli qaytish = bekor
    if price < lo + 0.1 * (hi - lo): return None           # tubidan short qilmaymiz
    bvol = sum(k[6] for k in bounce) / len(bounce)
    dvol = sum(k[6] for k in drop) / len(drop) / 3         # 15m hajmni 5m ga keltirish
    if bvol > dvol: return None                            # qaytishda xaridor kuchli
    cl1 = [k[4] for k in k1]
    if not (price < k1[-2][3] and price < ema(cl1, 9)[-1]): return None
    r = rsi([k[4] for k in k5])
    if r < 28: return None                                 # haddan tashqari sotilgan
    stop = max((top - price) / price * 100 + 0.8 * atr_pct(k5), 0.9)
    if stop > 3.0: return None
    score = impulse / max(atr_pct(k15), 0.1) + min(vol, 4) * 2 + (2 if t4[0] == -1 else 0) - stop
    return {"side": "SHORT", "score": round(score, 2), "stop_pct": round(stop, 2), "impulse": round(impulse, 2),
            "depth": round(depth, 2), "vol_ratio": round(vol, 2), "rsi5": round(r, 1), "funding": funding,
            "trend1h_age": t1[1], "trend4h_age": t4[1], "weak4h": t4[2]}
