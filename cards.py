"""Красивые карточки для Telegram (HTML), на русском."""
from datetime import datetime, timedelta, timezone

import config as C

LINE = "━━━━━━━━━━━━━━━━"
RES_RU = {"SL": "Стоп", "TRAIL": "Трейл", "TP3": "TP3", "TIMEOUT": "Таймаут"}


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


def money(v):
    if v >= 1e9:
        return f"${v / 1e9:.2f}B"
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    return f"${v / 1e3:.0f}K"


def oi_lines(side, oi):
    if not oi or (oi.get("value") is None and oi.get("chg15") is None):
        why = f" ({oi['err'][:60]})" if oi and oi.get("err") else ""
        return [f"• данные OI недоступны{why}"]
    if oi.get("chg15") is None:
        return [f"• OI сейчас: {money(oi['value'])} · динамика недоступна"
                + (f" ({oi['err'][:50]})" if oi.get("err") else "")]
    val = f" · {money(oi['value'])}" if oi.get("value") else ""
    src = oi.get("src", "Binance")
    tag = "OI" if src == "Binance" else f"OI ({src})"
    L = [f"• {tag}: <b>{pc(oi['chg15'])}</b> за ~15м · {pc(oi['chg5'])} за ~5м{val}"]
    if src != "Binance":
        L.append(f"• Binance OI недоступен — данные с {src}")
    up = oi["chg15"] >= C.OI_UP
    down = oi["chg15"] <= -C.OI_DOWN
    if side == "PUMP":
        if up:
            L.append("• Входят новые лонги — рост подтверждён ✅")
        elif down:
            L.append("• Рост на закрытии шортов (сквиз) — слабее ⚠️")
        else:
            L.append("• OI почти не изменился — нейтрально")
    else:
        if up:
            L.append("• Открываются новые шорты — падение подтверждено ✅")
        elif down:
            L.append("• Лонги закрываются/ликвидации — импульс может затухать ⚠️")
        else:
            L.append("• OI почти не изменился — нейтрально")
    return L


def signal_card(t, cmp, funding):
    pump = t["side"] == "PUMP"
    level = "Сопротивление" if pump else "Поддержка"
    head = "🟢 <b>PUMP • LONG</b>" if pump else "🔴 <b>DUMP • SHORT</b>"
    L = [
        head,
        f"{bar(t['score'])} <b>{t['score']:.0f}</b>/100",
        LINE,
        f"💎 <b>#{coin(t['symbol'])}</b>USDT · Binance Futures",
        LINE,
        f"📍 Вход:  <code>{fp(t['entry'])}</code>",
        f"🛑 Стоп:  <code>{fp(t['sl0'])}</code>  ({-t['sl_pct']:.2f}%)",
    ]
    for i, (tp, pct) in enumerate(zip(t["tps"], t["tp_pct"]), 1):
        L.append(f"🎯 TP{i}:   <code>{fp(tp)}</code>  (+{pct:.1f}% · x{C.LEVERAGE} ≈ +{pct * C.LEVERAGE:.0f}%)")
    L += [
        LINE,
        "📊 <b>Анализ</b>",
        f"• Движение (5м): <b>{pc(t['move5'])}</b>",
        f"• Объём: <b>×{t['vol_ratio']}</b> от среднего",
        f"• RSI: {t['rsi']:.0f} · расстояние до EMA20: {pc(t['ext'])}",
        f"• {level} пробито ✅ · свечей подряд: {t['streak']}/3",
        LINE,
        "📦 <b>Открытый интерес (OI)</b>",
    ]
    L += oi_lines(t["side"], t.get("oi"))
    L += [LINE, "🔀 <b>Сравнение бирж (3м · объём 24ч)</b>"]
    for name, mv, px, conf, vol in cmp["rows"]:
        v = f" · 💵 {money(vol)}" if vol else ""
        if mv is None:
            L.append(f"• {name}: —{v}")
        else:
            mark = "" if conf is None else (" ✅" if conf else " ⚠️")
            L.append(f"• {name}: {pc(mv)}{mark}{v}")
    if cmp.get("total_vol"):
        L.append(f"Σ Объём 24ч: <b>{money(cmp['total_vol'])}</b> · доля Binance {cmp['bn_share']:.0f}%")
    if 0 < cmp.get("bn_share", 100) < C.BN_SHARE_MIN:
        L.append(f"⚠️ Доля Binance всего <b>{cmp['bn_share']:.0f}%</b> — основная ликвидность на других "
                 f"биржах, возможно проскальзывание")
    if cmp["lag"]:
        L.append(f"⚡ Binance отстаёт от другой биржи на <b>{cmp['lag']:.2f}%</b> — можно успеть")
    if funding is not None:
        L.append(f"💸 Фандинг: {funding:+.4f}%")
    L += [
        LINE,
        f"⚙️ x{C.LEVERAGE} · Риск: не более 1% депозита",
        f"🕒 {local_now():%H:%M:%S}",
    ]
    return "\n".join(L)


def tp_reply(t, i):
    pct = t["tp_pct"][i]
    note = {0: "Стоп → <b>в безубыток</b> (на цену входа)",
            1: "Стоп → поднят до <b>TP1</b>",
            2: "Все цели выполнены 🏆"}[i]
    return (f"🎯 <b>TP{i + 1} достигнут!</b> #{coin(t['symbol'])}\n"
            f"+{pct:.1f}% (x{C.LEVERAGE} ≈ +{pct * C.LEVERAGE:.0f}%)\n{note}")


def close_reply(t):
    icons = {"SL": "🛑 <b>СТОП</b>",
             "TRAIL": "🔒 <b>Трейлинг-стоп</b> (прибыль сохранена)",
             "TP3": "🏆 <b>TP3 — позиция закрыта полностью</b>",
             "TIMEOUT": "⏱ <b>Время вышло</b>"}
    return (f"{icons.get(t['result'], t['result'])} #{coin(t['symbol'])}\n"
            f"Результат: <b>{pc(t['pnl_pct'])}</b> по цене · x{C.LEVERAGE}: <b>{pc(t['pnl_lev'])}</b>\n"
            f"Длительность: {t['dur_s'] // 60} мин {t['dur_s'] % 60} с")


def _stat(trs):
    n = len(trs)
    w = sum(1 for t in trs if t["pnl_pct"] - C.FEE_PCT > 0)
    tot = sum(t["pnl_lev"] for t in trs)
    return n, w, (w / n * 100 if n else 0), tot


def _oi15(t):
    o = t.get("oi")
    return o.get("chg15") if o else None


def daily_report(trades):
    now = local_now()
    L = [f"📅 <b>Дневной отчёт</b> · {now:%d.%m.%Y}", LINE]
    if not trades:
        L.append("Сегодня сигналов не было. Фильтры строгие — это нормально.")
        return "\n".join(L)

    n, w, wr, tot = _stat(trades)
    L += [f"📈 Всего сделок: <b>{n}</b> · ✅ {w} · ❌ {n - w}",
          f"🎯 Винрейт: <b>{wr:.0f}%</b>",
          f"💰 Итого (x{C.LEVERAGE}, с комиссией): <b>{tot:+.1f}%</b>",
          LINE, "<b>По направлениям</b>"]
    for side, label in (("PUMP", "🟢 PUMP/LONG"), ("DUMP", "🔴 DUMP/SHORT")):
        s = [t for t in trades if t["side"] == side]
        if s:
            a, b, r, tt = _stat(s)
            L.append(f"{label}: {a} шт · винрейт {r:.0f}% · {tt:+.1f}%")
        else:
            L.append(f"{label}: сигналов нет")

    res = {}
    for t in trades:
        k = RES_RU.get(t["result"], t["result"])
        res[k] = res.get(k, 0) + 1
    L += [LINE, "<b>Исходы</b>: " + " · ".join(f"{k} {v}" for k, v in res.items())]

    best = max(trades, key=lambda t: t["pnl_lev"])
    worst = min(trades, key=lambda t: t["pnl_lev"])
    L += [f"🥇 Лучшая: #{coin(best['symbol'])} {pc(best['pnl_lev'])}",
          f"🥶 Худшая: #{coin(worst['symbol'])} {pc(worst['pnl_lev'])}"]

    # ---- Подтверждение биржами ----
    with_c = [t for t in trades if t.get("confirms", 0) >= 1]
    no_c = [t for t in trades if t.get("confirms", 0) == 0]
    L += [LINE, "<b>Подтверждение биржами</b>"]
    if with_c:
        L.append(f"Другая биржа подтвердила: {len(with_c)} шт · винрейт {_stat(with_c)[2]:.0f}%")
    if no_c:
        L.append(f"Без подтверждения: {len(no_c)} шт · винрейт {_stat(no_c)[2]:.0f}%")

    # ---- OI ----
    oi_up = [t for t in trades if (_oi15(t) is not None and _oi15(t) >= C.OI_UP)]
    oi_other = [t for t in trades if (_oi15(t) is not None and _oi15(t) < C.OI_UP)]
    if oi_up or oi_other:
        L += [LINE, "<b>Открытый интерес (OI)</b>"]
        if oi_up:
            L.append(f"OI рос (≥{C.OI_UP:g}%): {len(oi_up)} шт · винрейт {_stat(oi_up)[2]:.0f}%")
        if oi_other:
            L.append(f"OI не рос: {len(oi_other)} шт · винрейт {_stat(oi_other)[2]:.0f}%")

    # ---- Слабые места ----
    tips = []
    for side, name, par in (("PUMP", "LONG", "PUMP_MOVE"), ("DUMP", "SHORT", "DUMP_MOVE")):
        s = [t for t in trades if t["side"] == side]
        if len(s) >= 3 and _stat(s)[2] < 45:
            tips.append(f"Винрейт {name} низкий — поднимите {par} и VOL_RATIO или MIN_SCORE до 75+.")
    fast = [t for t in trades if t["result"] == "SL" and t["dur_s"] < 120]
    if len(fast) >= 2:
        tips.append(f"{len(fast)} стопа сработали за 2 минуты — вход поздний или стоп узкий "
                    f"(попробуйте SL_MIN +0.3%).")
    gave_back = [t for t in trades if t["pnl_pct"] - C.FEE_PCT <= 0 and t["mfe"] >= 1.0]
    if len(gave_back) >= 2:
        tips.append(f"{len(gave_back)} сделки были в плюсе больше +1%, но закрылись в минус — "
                    f"приблизьте TP1 к 1.5%.")
    to = [t for t in trades if t["result"] == "TIMEOUT"]
    if len(to) >= 2:
        tips.append(f"{len(to)} сделки закрыты по времени — движение вялое, поднимите VOL_RATIO.")
    if with_c and no_c and _stat(with_c)[2] > _stat(no_c)[2] + 15:
        tips.append("Подтверждение другой биржей повышает винрейт — пропускайте сигналы без него.")
    if len(oi_up) >= 2 and len(oi_other) >= 2 and _stat(oi_up)[2] > _stat(oi_other)[2] + 15:
        tips.append("Сигналы с ростом OI работают лучше — увеличьте OI_BONUS и OI_PENALTY.")
    L += [LINE, "🔧 <b>Слабые места</b>"]
    L += [f"• {x}" for x in tips] if tips else ["• Явных слабостей нет — настройки не меняйте."]
    return "\n".join(L)


def status_card(i):
    ok = i["ws_age"] < 15
    ex = " · ".join(f"{C.EX_NAMES.get(n, n)} {'✅' if v else '❌'}" for n, v in i["ex"].items())
    L = ["📊 <b>Статус бота</b>", LINE,
         f"🔌 Binance WS: {'✅' if ok else '❌'} ({i['ws_age']:.1f} с) · монет: {i['symbols']}",
         f"🔀 {ex}", LINE]
    t = i["active"]
    if t:
        d = 1 if t["side"] == "PUMP" else -1
        side = "🟢 LONG" if d == 1 else "🔴 SHORT"
        L.append(f"🎯 Активный сигнал: {side} <b>#{coin(t['symbol'])}</b>")
        L.append(f"Вход: <code>{fp(t['entry'])}</code> · TP: {t['tp_hit']}/{len(t['tps'])}")
        if i["price"]:
            g = d * (i["price"] / t["entry"] - 1) * 100
            L.append(f"Сейчас: <code>{fp(i['price'])}</code> · {pc(g)} (x{C.LEVERAGE}: {pc(g * C.LEVERAGE)})")
    else:
        L.append("🎯 Активного сигнала нет — сканирую рынок")
    L += [LINE, f"⚙️ Мин. объём {money(C.MIN_VOL_24H)} · MIN_SCORE {C.MIN_SCORE:g}",
          f"🕒 {local_now():%H:%M:%S}"]
    return "\n".join(L)


def stats_card(today, alltime):
    L = ["📈 <b>Статистика</b>", LINE]
    for title, trs in (("Сегодня", today), (f"Всего (последние {len(alltime)})", alltime)):
        if not trs:
            L.append(f"<b>{title}</b>: сделок нет")
            continue
        n, w, wr, tot = _stat(trs)
        L.append(f"<b>{title}</b>: {n} шт · ✅ {w} · ❌ {n - w} · винрейт {wr:.0f}% · {tot:+.1f}%")
        for side, label in (("PUMP", "🟢 LONG"), ("DUMP", "🔴 SHORT")):
            s = [t for t in trs if t["side"] == side]
            if s:
                a, b, r, tt = _stat(s)
                L.append(f"   {label}: {a} шт · {r:.0f}% · {tt:+.1f}%")
    L.append(f"(x{C.LEVERAGE}, с комиссией)")
    return "\n".join(L)


def settings_card():
    return "\n".join([
        "⚙️ <b>Текущие настройки</b>", LINE,
        f"Мин. объём 24ч: {money(C.MIN_VOL_24H)} · MIN_SCORE: {C.MIN_SCORE:g}",
        f"🟢 PUMP: движение ≥{C.PUMP_MOVE:g}% (макс {C.PUMP_MAX:g}%) · стоп {C.SL_MIN_L:g}–{C.SL_MAX_L:g}%",
        f"🔴 DUMP: движение ≥{C.DUMP_MOVE:g}% (макс {C.DUMP_MAX:g}%) · стоп {C.SL_MIN_S:g}–{C.SL_MAX_S:g}%",
        f"Объём ×{C.VOL_RATIO:g} · TP LONG {'/'.join(f'{x:g}' for x in C.TPS_PUMP)}% · "
        f"TP SHORT {'/'.join(f'{x:g}' for x in C.TPS_DUMP)}%",
        f"OI: рост ≥{C.OI_UP:g}% (+{C.OI_BONUS:g}) · падение ≥{C.OI_DOWN:g}% (−{C.OI_PENALTY:g})",
        f"Доля Binance ≥{C.BN_SHARE_MIN:g}% (иначе −{C.BN_SHARE_PENALTY:g})",
        f"Плечо x{C.LEVERAGE} · пауза по монете {C.COOLDOWN_MIN} мин · таймаут {C.MAX_TRADE_MIN} мин",
        f"Отчёт в {C.REPORT_TIME} (UTC+{C.TZ_OFFSET})", LINE,
        "Меняются в Render → Environment.",
    ])
