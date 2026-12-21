"""Pump/Dump signal boti — Binance Futures. Python 3.11.9"""
import asyncio
import logging
import time
from datetime import timedelta

import aiohttp
from aiohttp import web

import csv
import io

import cards
import config as C
import exits
import symbols
import strategy
from feeds import Exchanges, Market
from tg import KEYBOARD, Telegram
from tracker import Tracker
from trader import Trader

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


async def scan_loop(bn, ex, tr, tg):
    while True:
        await asyncio.sleep(C.SCAN_INTERVAL)
        try:
            if tr.active or time.time() - bn.last_msg > 15:
                continue

            cands = []
            for sym, ser in list(bn.series.items()):
                if bn.qvol.get(sym, 0) < C.MIN_VOL_24H or tr.in_cooldown(sym):
                    continue
                # avto-savdoda: faqat Binance'da ham bor coinlar
                if tr.trader and tr.trader.inf and not symbols.to_binance(sym, tr.trader.inf):
                    continue
                m1 = ser.change(60)          # 1 daqiqalik harakat - erta ushlash
                m3 = ser.change(180)
                if m1 is None and m3 is None:
                    continue
                s_up = max((m3 or 0) / C.PRE_MOVE, (m1 or 0) / C.PRE_MOVE_1M)
                s_dn = max(-(m3 or 0) / C.PRE_MOVE, -(m1 or 0) / C.PRE_MOVE_1M)
                mv = m3 if m3 is not None else m1
                if s_up >= 1 and s_up >= s_dn:
                    cands.append(("PUMP", sym, mv, s_up))
                elif s_dn >= 1:
                    cands.append(("DUMP", sym, mv, s_dn))
            cands.sort(key=lambda x: -x[3])
            cands = [x[:3] for x in cands[:C.MAX_CANDIDATES]]
            if not cands:
                continue

            klines = await asyncio.gather(*[bn.klines(s) for _, s, _ in cands])
            passed = []
            for (side, sym, m3), kl in zip(cands, klines):
                if not kl:
                    continue
                price = bn.price[sym]
                sig = strategy.analyze(side, kl, price)
                if sig:
                    passed.append((sig, sym, m3, price))
            if not passed:
                continue

            # OI faqat strategiyadan o'tgan nomzodlar uchun so'raladi (limitni tejash)
            ois = await asyncio.gather(*[bn.oi(sym) for _, sym, _, _ in passed])
            best = None
            for (sig, sym, m3, price), oi in zip(passed, ois):
                cmp = ex.compare(sym, sig["side"], m3, price, bn.qvol.get(sym, 0.0))
                bonus = 4 if cmp["lag"] else 0       # "tasdiq" bali olib tashlandi: deyarli doim bor edi
                bonus -= 6 if cmp["opposite"] else 0
                if 0 < cmp["bn_share"] < C.BN_SHARE_MIN:
                    bonus -= C.BN_SHARE_PENALTY          # likvidlik asosan boshqa birjalarda
                if oi and oi.get("chg15") is not None:
                    if oi["chg15"] >= C.OI_UP:
                        bonus += C.OI_BONUS
                    elif oi["chg15"] <= -C.OI_DOWN:
                        bonus -= C.OI_PENALTY
                sig["score"] = round(max(0, min(100, sig["score"] + bonus)), 1)
                sig["oi"] = oi
                if sig["score"] >= C.MIN_SCORE and (best is None or sig["score"] > best[0]["score"]):
                    best = (sig, sym, cmp)

            if best:
                sig, sym, cmp = best
                t = {
                    "symbol": sym, "side": sig["side"], "entry": sig["price"],
                    "sl0": sig["sl"], "sl": sig["sl"], "sl_pct": sig["sl_pct"],
                    "tps": sig["tps"], "tp_pct": sig["tp_pct"], "tp_hit": 0,
                    "score": sig["score"], "move5": sig["move5"], "vol_ratio": sig["vol_ratio"],
                    "rsi": sig["rsi"], "ext": sig["ext"], "streak": sig["streak"],
                    "mode": sig["mode"], "move2": sig["move2"], "wick": sig["wick"],
                    "live": exits.live_name(),
                    "sim": {n: exits.new_state(sig["sl_pct"]) for n in exits.PROFILES},
                    "confirms": cmp["confirms"], "oi": sig.get("oi"), "opened": time.time(), "mfe": 0.0, "mae": 0.0,
                }
                text = cards.signal_card(t, cmp, bn.funding.get(sym))
                await tr.open(tg, t, text)
                log.info("SIGNAL %s %s score=%s", sig["side"], sym, sig["score"])
        except Exception:
            log.exception("scan xato")


async def report_loop(tr, tg):
    h, m = map(int, C.REPORT_TIME.split(":"))
    while True:
        now = cards.local_now()
        target = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            await tr.send_report(tg)
        except Exception:
            log.exception("hisobot xato")


async def main():
    async with aiohttp.ClientSession() as session:
        bn, ex, tg, tr = Market(session), Exchanges(session), Telegram(session), Tracker()
        trader = Trader(session, bn)
        trader.tr, trader.tg, tr.trader = tr, tg, trader
        tg.subs = tr.s["subs"]          # obunachilar tracker holati bilan saqlanadi

        def status_info():
            a = tr.active
            return {"ws_age": time.time() - bn.last_msg, "symbols": len(bn.series), "ex": ex.ok,
                    "active": a, "price": bn.price.get(a["symbol"]) if a else None}

        async def oi_diag(sym):
            sym = sym.upper()
            sym = sym if sym.endswith("USDT") else sym + "USDT"
            o = await bn.oi(sym)
            L = [f"🔎 <b>OI диагностика</b> · {sym}"]
            L.append(f"Текущий OI: {cards.money(o['value']) if o['value'] else '—'}")
            if o["chg15"] is not None:
                L.append(f"Изменение: {o['chg5']:+.2f}% (~5м) · {o['chg15']:+.2f}% (~15м)")
            L.append(f"Источник: {o.get('src', 'Bybit')}")
            if o.get("binance_err"):
                L.append(f"Binance: {o['binance_err']}")
            L.append(f"Ошибка: {o['err']}" if o["err"] else "✅ OI работает")
            return "\n".join(L)

        def export_csv():
            cols = ["time", "symbol", "side", "mode", "score", "move5", "move2", "vol_ratio", "rsi", "ext",
                    "wick", "streak", "confirms", "oi15", "sl_pct", "result", "pnl_pct", "pnl_lev",
                    "mfe", "mae", "dur_s"] + [f"var_{n}" for n in exits.PROFILES]
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(cols)
            for t in tr.s["trades"]:
                oi = (t.get("oi") or {}).get("chg15")
                row = [time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t["opened"] + C.TZ_OFFSET * 3600))]
                for k in cols[1:]:
                    if k == "oi15":
                        row.append("" if oi is None else round(oi, 2))
                    elif k.startswith("var_"):
                        row.append((t.get("variants") or {}).get(k[4:], {}).get("pnl_lev", ""))
                    else:
                        v = t.get(k, "")
                        row.append(round(v, 3) if isinstance(v, float) else v)
                w.writerow(row)
            return buf.getvalue().encode("utf-8")

        tg.ctx = {
            "export": export_csv,
            "oi": oi_diag,
            "status": lambda: cards.status_card(status_info()),
            "stats": lambda: cards.stats_card(tr.today_trades(), tr.s["trades"]),
            "report": lambda: cards.daily_report(tr.today_trades()),
            "settings": cards.settings_card,
            "trade": trader.command,
            "trade_status": trader.status_text,
        }

        async def health(_):
            return web.json_response({
                "status": "ok", "ws_age_s": round(time.time() - bn.last_msg, 1),
                "symbols": len(bn.series), "active": (tr.active or {}).get("symbol"), "trading": trader.ready,
                "exchanges": ex.ok})

        app = web.Application()
        app.router.add_get("/", health)
        app.router.add_get("/health", health)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", C.PORT).start()
        log.info("Server :%s ishga tushdi", C.PORT)

        await tg.send("🤖 <b>Pump/Dump бот запущен</b>\nBybit → Binance · " + ("авто-торговля: " + trader.mode() if trader.ready else "режим сигналов") + " · OI включён",
                      to=C.CHAT_IDS, markup=KEYBOARD)
        await asyncio.gather(
            bn.run_ws(), ex.run(),
            scan_loop(bn, ex, tr, tg), tr.monitor(bn, tg), report_loop(tr, tg), tg.poll(tr.save), trader.run(),
        )


if __name__ == "__main__":
    asyncio.run(main())
