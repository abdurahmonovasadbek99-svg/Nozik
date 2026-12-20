"""Профили выхода. Один (LIVE_PROFILE) идёт в сигнал, остальные считаются теоретически
на тех же сигналах — по отчёту видно, какой выход лучше. Всё в % от цены входа (g>0 = в нашу сторону)."""
import config as C

PROFILES = {
    # A: старый — TP 2/4/7, стоп в б/у только после TP1
    "A": dict(name="Старый 2/4/7", tps=[2.0, 4.0, 7.0], split=[0.4, 0.3, 0.3],
              sl_after=[0.0, 2.0, 4.0], be_at=None, be_lock=0.0, trail=None, trail_start=0.0),
    # B: ближе цели 1.5/3/5 + безубыток уже с +1% + трейлинг 1% от пика
    "B": dict(name="1.5/3/5 + б/у + трейл", tps=[1.5, 3.0, 5.0], split=[0.4, 0.3, 0.3],
              sl_after=[0.3, 1.5, 3.0], be_at=1.0, be_lock=0.15, trail=1.0, trail_start=1.5),
    # C: половина на 1.5%, остаток только на трейлинге 0.8% (ловит длинные пампы)
    "C": dict(name="50% + трейл", tps=[1.5], split=[0.5],
              sl_after=[0.3], be_at=1.0, be_lock=0.15, trail=0.8, trail_start=1.5),
}


def live_name():
    return C.LIVE_PROFILE if C.LIVE_PROFILE in PROFILES else "B"


def new_state(sl_pct):
    return {"sl": -abs(sl_pct), "peak": 0.0, "tp_hit": 0, "real": 0.0, "rem": 1.0,
            "be": False, "done": False, "res": None, "pnl": None}


def _close(st, g, res):
    st.update(done=True, res=res, pnl=round(st["real"] + st["rem"] * g, 4))
    return [("CLOSE", res)]


def step(st, pf, g, timeout=False):
    """Один тик цены. Возвращает события: ("TP", i) / ("BE",) / ("CLOSE", результат)."""
    if st["done"]:
        return []
    ev = []
    if g <= st["sl"]:
        return _close(st, g, "SL" if st["sl"] < 0 else "TRAIL")
    st["peak"] = max(st["peak"], g)

    while st["tp_hit"] < len(pf["tps"]) and g >= pf["tps"][st["tp_hit"]]:
        i = st["tp_hit"]
        st["tp_hit"] += 1
        st["real"] += pf["split"][i] * pf["tps"][i]
        st["rem"] -= pf["split"][i]
        st["sl"] = max(st["sl"], pf["sl_after"][i])
        ev.append(("TP", i))
    if st["rem"] <= 1e-9:
        return ev + _close(st, g, "TP3")

    if pf["be_at"] and not st["be"] and st["peak"] >= pf["be_at"]:
        st["be"] = True
        if st["sl"] < pf["be_lock"]:
            st["sl"] = pf["be_lock"]
            ev.append(("BE",))
    if pf["trail"] and st["peak"] >= pf["trail_start"]:
        st["sl"] = max(st["sl"], st["peak"] - pf["trail"])

    if timeout:
        return ev + _close(st, g, "TIMEOUT")
    return ev
