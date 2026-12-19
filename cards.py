"""Telegram uchun chiroyli kartalar (HTML)."""
from datetime import datetime, timedelta, timezone

import config as C

LINE = "━━━━━━━━━━━━━━━━"


def fp(p):
    if p >= 100:
        return f"{p:.2f}"
    if p >= 1:
        return f"{p:.4f}"
    if p >= 0.01:
        return f"{p:.5f}"
    return f"{p:.8f}"


def local_now():
    return datetime.now(timezone.utc) + timedelta(hours=C.TZ_OFFSET)


def pc(x):
    return f"{x:+.2f}%"


def bar(score):
    n = max(0, min(10, round(score / 10)))
    return "▰" * n + "▱" * (10 - n)


def coin(sym):
    return sym[:-4] if sym.endswith("USDT") else sym


def signal_card(t, cmp, funding):
    pump = t["side"] == "PUMP"
    d = 1 if pump else -1
    level = "Qarshilik" if pump else "Qo'llab-quvvat"
    head = "🟢 <b>PUMP • LONG</b>" if pump else "🔴 <b>DUMP • SHORT</b>"
    L = [
        f"{head}",
        f"{bar(t['score'])} <b>{t['score']:.0f}</b>/100",
        LINE,
        f"💎 <b>#{coin(t['symbol'])}</b>USDT · Binance Futures",
        LINE,
        f"📍 Kirish:  <code>{fp(t['entry'])}</code>",
        f"🛑 Stop:    <code>{fp(t['sl0'])}</code>  ({-t['sl_pct']:.2f}%)",
    ]
    for i, (tp, pct) in enumerate(zip(t["tps"], t["tp_pct"]), 1):
        lev = pct * C.LEVERAGE
        L.append(f"🎯 TP{i}:     <code>{fp(tp)}</code>  (+{pct:.1f}% · x{C.LEVERAGE} ≈ +{lev:.0f}%)")
    L += [
        LINE,
        "📊 <b>Tahlil</b>",
        f"• Harakat (5m): <b>{pc(t['move5'])}</b>",
        f"• Hajm: <b>×{t['vol_ratio']}</b> o'rtachadan",
        f"• RSI: {t['rsi']:.0f} · EMA20 masofa: {pc(t['ext'])}",
        f"• {level} buzildi ✅ · ketma-ket shamlar: {t['streak']}/3",
        LINE,
        "🔀 <b>Birjalar solishtiruvi (3m)</b>",
    ]
    for name, mv, px, conf in cmp["rows"]:
        if mv is None:
            L.append(f"• {name}: —")
        else:
            mark = "" if conf is None else (" ✅" if conf else " ⚠️")
            L.append(f"• {name}: {pc(mv)}{mark}")
    if cmp["lag"]:
        L.append(f"⚡ Binance boshqa birjadan <b>{cmp['lag']:.2f}%</b> orqada (ushlab qolish imkoni)")
    if funding is not None:
        L.append(f"💸 Funding: {funding:+.4f}%")
    L += [
        LINE,
        f"⚙️ x{C.LEVERAGE} · Risk: depozitning 1% dan oshmasin",
        f"🕒 {local_now():%H:%M:%S}",
    ]
    return "\n".join(L)


def tp_reply(t, i):
    pct = t["tp_pct"][i]
    note = {0: "Stop → <b>breakeven</b> (kirish narxiga)",
            1: "Stop → <b>TP1</b> ga ko'tarildi",
            2: "Barcha maqsadlar bajarildi 🏆"}[i]
    return (f"🎯 <b>TP{i + 1} bajarildi!</b> #{coin(t['symbol'])}\n"
            f"+{pct:.1f}% (x{C.LEVERAGE} ≈ +{pct * C.LEVERAGE:.0f}%)\n{note}")


def close_reply(t):
    icons = {"SL": "🛑 <b>STOP</b>", "TRAIL": "🔒 <b>Trailing stop</b> (foyda saqlandi)",
             "TP3": "🏆 <b>TP3 — to'liq yopildi</b>", "TIMEOUT": "⏱ <b>Vaqt tugadi</b>"}
    return (f"{icons.get(t['result'], t['result'])} #{coin(t['symbol'])}\n"
            f"Natija: <b>{pc(t['pnl_pct'])}</b> narx · x{C.LEVERAGE}: <b>{pc(t['pnl_lev'])}</b>\n"
            f"Davomiyligi: {t['dur_s'] // 60} daq {t['dur_s'] % 60} s")


def _stat(trs):
    n = len(trs)
    w = sum(1 for t in trs if t["pnl_pct"] - C.FEE_PCT > 0)
    tot = sum(t["pnl_lev"] for t in trs)
    return n, w, (w / n * 100 if n else 0), tot


def daily_report(trades):
    now = local_now()
    L = [f"📅 <b>Kunlik hisobot</b> · {now:%d.%m.%Y}", LINE]
    if not trades:
        L.append("Bugun signal bo'lmadi. Filtrlar qattiq — bu normal holat.")
        return "\n".join(L)

    n, w, wr, tot = _stat(trades)
    L += [f"📈 Jami savdo: <b>{n}</b> · ✅ {w} · ❌ {n - w}",
          f"🎯 Winrate: <b>{wr:.0f}%</b>",
          f"💰 Umumiy (x{C.LEVERAGE}, komissiya bilan): <b>{tot:+.1f}%</b>",
          LINE, "<b>Yo'nalish bo'yicha</b>"]
    for side, label in (("PUMP", "🟢 PUMP/LONG"), ("DUMP", "🔴 DUMP/SHORT")):
        s = [t for t in trades if t["side"] == side]
        if s:
            a, b, r, tt = _stat(s)
            L.append(f"{label}: {a} ta · winrate {r:.0f}% · {tt:+.1f}%")
        else:
            L.append(f"{label}: signal yo'q")

    res = {}
    for t in trades:
        res[t["result"]] = res.get(t["result"], 0) + 1
    L += [LINE, "<b>Natijalar</b>: " + " · ".join(f"{k} {v}" for k, v in res.items())]

    best = max(trades, key=lambda t: t["pnl_lev"])
    worst = min(trades, key=lambda t: t["pnl_lev"])
    L += [f"🥇 Eng yaxshi: #{coin(best['symbol'])} {pc(best['pnl_lev'])}",
          f"🥶 Eng yomon: #{coin(worst['symbol'])} {pc(worst['pnl_lev'])}"]

    # ---- Birja tasdig'i ta'siri ----
    with_c = [t for t in trades if t.get("confirms", 0) >= 1]
    no_c = [t for t in trades if t.get("confirms", 0) == 0]
    if with_c or no_c:
        L += [LINE, "<b>Birja tasdig'i</b>"]
        if with_c:
            L.append(f"Boshqa birja tasdiqlagan: {len(with_c)} ta · winrate {_stat(with_c)[2]:.0f}%")
        if no_c:
            L.append(f"Tasdiqsiz: {len(no_c)} ta · winrate {_stat(no_c)[2]:.0f}%")

    # ---- Zaif tomonlar (avtomatik tahlil) ----
    tips = []
    for side, name in (("PUMP", "LONG"), ("DUMP", "SHORT")):
        s = [t for t in trades if t["side"] == side]
        if len(s) >= 3 and _stat(s)[2] < 45:
            tips.append(f"{name} winrate past — {'PUMP_MOVE' if side == 'PUMP' else 'DUMP_MOVE'} "
                        f"va VOL_RATIO ni oshiring yoki MIN_SCORE ni 75+ qiling.")
    fast = [t for t in trades if t["result"] == "SL" and t["dur_s"] < 120]
    if len(fast) >= 2:
        tips.append(f"{len(fast)} ta stop 2 daqiqa ichida urildi — kirish kech yoki stop tor "
                    f"(SL_MIN ni 0.3% oshirib ko'ring).")
    gave_back = [t for t in trades if t["pnl_pct"] - C.FEE_PCT <= 0 and t["mfe"] >= 1.0]
    if len(gave_back) >= 2:
        tips.append(f"{len(gave_back)} ta savdo +1% dan ko'p foydada edi, lekin zararga tushdi — "
                    f"TP1 ni 1.5% ga yaqinlashtiring.")
    to = [t for t in trades if t["result"] == "TIMEOUT"]
    if len(to) >= 2:
        tips.append(f"{len(to)} ta savdo vaqt tugashi bilan yopildi — harakat sust, VOL_RATIO ni oshiring.")
    if with_c and no_c and _stat(with_c)[2] > _stat(no_c)[2] + 15:
        tips.append("Birja tasdig'i winrate'ni oshirmoqda — tasdiqsiz signallarni o'tkazib yuboring.")
    L += [LINE, "🔧 <b>Zaif tomonlar</b>"]
    L += [f"• {x}" for x in tips] if tips else ["• Aniq zaiflik topilmadi — sozlamani o'zgartirmang."]
    return "\n".join(L)
