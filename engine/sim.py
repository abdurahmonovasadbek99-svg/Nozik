"""
engine/sim.py
Savdo simulyatsiyasi uchun YAGONA joy. (v9.1 Xatolar tuzatildi)
"""
from __future__ import annotations
from typing import Optional, Tuple

_BYBIT_SPECIAL = {"D": 86_400_000, "W": 604_800_000, "M": 2_592_000_000}
_UNIT_MS = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}

def tf_ms(interval: str) -> int:
    if interval in _BYBIT_SPECIAL: return _BYBIT_SPECIAL[interval]
    return int(interval) * 60_000

def bn_ms(interval: str) -> int:
    return int(interval[:-1]) * _UNIT_MS[interval[-1]]

def cost_r(entry: float, sl: float, fee_pct: float, slip_pct: float) -> float:
    if entry <= 0: return 0.0
    risk_pct = abs(entry - sl) / entry * 100
    if risk_pct <= 0: return 0.0
    return 2 * (fee_pct + slip_pct) / risk_pct

def step(side: str, entry: float, sl: float, tp1: float, tp2: float,
         rr1: float, rr2: float, hit1: bool, hi: float, lo: float, be_armed: bool = False,
         early_r: float = 0.0, mfe_prev: float = 0.0
         ) -> Tuple[bool, Optional[str], Optional[float]]:
    """Bitta YOPILGAN sham. v10: KONSERVATIV tartib — bir shamda stop ham, TP ham bo'lsa
    avval STOP hisoblanadi (eski kod avval TP1 ni hisoblab, natijani chiroyli ko'rsatardi)."""
    long_ = side == "LONG"
    stop = entry if (hit1 or be_armed) else sl
    stop_r = 0.0
    if hit1 and early_r > 0:
        risk = abs(entry - sl)
        stop_r = max(0.0, mfe_prev - early_r)
        if risk > 0 and stop_r > 0:
            stop = entry + (stop_r * risk if long_ else -stop_r * risk)
    if (lo <= stop) if long_ else (hi >= stop):
        if hit1:
            return hit1, ("trail" if stop_r > 0.05 else "be"), 0.5 * rr1 + 0.5 * stop_r
        return hit1, ("be0" if be_armed else "sl"), (0.0 if be_armed else -1.0)

    if not hit1 and ((hi >= tp1) if long_ else (lo <= tp1)):
        hit1 = True
    if hit1 and ((hi >= tp2) if long_ else (lo <= tp2)):
        return True, "tp2", 0.5 * rr1 + 0.5 * rr2
    return hit1, None, None

def expire_gross(side: str, entry: float, sl: float, rr1: float,
                 hit1: bool, last_close: float) -> float:
    risk = abs(entry - sl)
    if risk <= 0: return 0.0
    move = (last_close - entry) if side == "LONG" else (entry - last_close)
    r_close = move / risk
    if hit1: return 0.5 * rr1 + 0.5 * max(r_close, 0.0)
    return max(r_close, -1.0)

# ----------------------------------------------------------- 3 ta TP
W3 = (0.4, 0.3, 0.3)

def step3(side: str, entry: float, sl: float, tp1: float, tp2: float, tp3: float,
          rr1: float, rr2: float, rr3: float, stage: int, hi: float, lo: float, be_armed: bool = False,
          runner: bool = False, run_mfe: float = 0.0, trail_r: float = 1.0, early_r: float = 0.0
          ) -> Tuple[int, Optional[str], Optional[float]]:
    """Bitta YOPILGAN sham. v10: avval stop (eski bosqich bo'yicha), keyin TP bosqichlari.
    v10.1 runner=True: TP3 urilganda yopilmaydi (stage=3), qoldiq 30% trail bilan yuradi:
    stop = max(TP2, shamdan OLDINGI cho'qqi(R) - trail_r). Yopilsa status 'run'."""
    long_ = side == "LONG"
    if runner and stage >= 3:
        risk = abs(entry - sl)
        stop_r = max(rr2, run_mfe - trail_r)
        stop = entry + (stop_r * risk if long_ else -stop_r * risk)
        if (lo <= stop) if long_ else (hi >= stop):
            return 3, "run", W3[0] * rr1 + W3[1] * rr2 + W3[2] * stop_r
        return 3, None, None
    risk = abs(entry - sl)
    stop_r = 0.0 if stage <= 1 else rr1                      # qat'iy pol: TP1 dan keyin kirish, TP2 dan keyin TP1
    if early_r > 0 and stage in (1, 2):
        stop_r = max(stop_r, run_mfe - early_r)               # erta trail
    if stage == 0:
        stop = entry if be_armed else sl
    else:
        stop = entry + (stop_r * risk if long_ else -stop_r * risk) if risk > 0 else (entry if stage == 1 else tp1)
    if (lo <= stop) if long_ else (hi >= stop):
        if stage == 0:
            return (0, "be0", 0.0) if be_armed else (0, "sl", -1.0)
        if stage == 1:
            return 1, ("trail" if stop_r > 0.05 else "be"), W3[0] * rr1 + (1 - W3[0]) * stop_r
        return 2, ("trail" if stop_r > rr1 + 0.05 else "lock"), W3[0] * rr1 + W3[1] * rr2 + W3[2] * stop_r

    if stage == 0 and ((hi >= tp1) if long_ else (lo <= tp1)):
        stage = 1
    if stage == 1 and ((hi >= tp2) if long_ else (lo <= tp2)):
        stage = 2
    if stage == 2 and ((hi >= tp3) if long_ else (lo <= tp3)):
        if runner:
            return 3, None, None
        return 3, "tp3", W3[0] * rr1 + W3[1] * rr2 + W3[2] * rr3
    return stage, None, None

def expire_gross3(side: str, entry: float, sl: float, rr1: float, rr2: float,
                  stage: int, last_close: float) -> float:
    risk = abs(entry - sl)
    if risk <= 0: return 0.0
    r_close = ((last_close - entry) if side == "LONG" else (entry - last_close)) / risk
    if stage == 0: return max(r_close, -1.0)
    if stage == 1: return W3[0] * rr1 + (1 - W3[0]) * max(r_close, 0.0)
    if stage >= 3:
        return W3[0] * rr1 + W3[1] * rr2 + W3[2] * max(r_close, rr2)
    return W3[0] * rr1 + W3[1] * rr2 + W3[2] * max(r_close, rr1)
