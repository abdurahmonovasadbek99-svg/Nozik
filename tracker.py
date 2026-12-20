"""Faol signal holati, TP/SL kuzatuvi va statistika."""
import asyncio
import json
import os
import time

import cards
import config as C
import exits


class Tracker:
    def __init__(self):
        os.makedirs(C.DATA_DIR, exist_ok=True)
        self.path = os.path.join(C.DATA_DIR, "state.json")
        self.s = {"active": None, "trades": [], "msgs": [], "cooldown": {}, "last_report": "", "subs": [], "shadows": []}
        try:
            with open(self.path) as f:
                self.s.update(json.load(f))
        except Exception:
            pass
        self.trader = None               # trader.Trader (main.py ulaydi)
        self._tasks = set()
        self.s["msgs"] = [m for m in self.s["msgs"] if isinstance(m, list)]
        self.s.setdefault("shadows", [])
        if self.s["active"] and "sim" not in self.s["active"]:
            self.s["active"] = None          # eski formatdagi ochiq signal - tashlab yuboriladi

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

    def _bg(self, coro):
        """Fon vazifasi (scan/monitor to'xtab qolmasligi uchun)."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @property
    def active(self):
        return self.s["active"]

    def in_cooldown(self, sym):
        return self.s["cooldown"].get(sym, 0) > time.time()

    async def open(self, tg, t, text):
        ids = await tg.send(text)
        t["msg_ids"] = dict(ids)                       # {chat: message_id} - reply uchun
        t["msgids"] = [[c, m] for c, m in ids.items()]  # tozalash uchun
        self.s["msgs"].extend(t["msgids"])
        self.s["active"] = t
        self.s["cooldown"][t["symbol"]] = time.time() + C.COOLDOWN_MIN * 60
        self.save()
        if self.trader:
            self._bg(self.trader.on_signal(t))      # real savdo (yoqilgan bo'lsa)

    async def _reply(self, tg, t, text):
        ids = await tg.send(text, reply_to=t.get("msg_ids"))
        for c, m in ids.items():
            t["msgids"].append([c, m])
            self.s["msgs"].append([c, m])

    async def _close(self, tg, t, price):
        ls = t["sim"][t["live"]]
        if self.trader and not t.get("real_done"):
            await self.trader.close_for(t, "сигнал закрыт: " + str(ls["res"]))
        pnl = ls["pnl"]
        var, pend = {}, {}
        for n, st in t["sim"].items():
            if st["done"]:
                var[n] = {"pnl_lev": round((st["pnl"] - C.FEE_PCT) * C.LEVERAGE, 2), "res": st["res"]}
            else:
                pend[n] = st
        t.update(result=ls["res"], exit=price, closed=time.time(),
                 pnl_pct=round(pnl, 3), pnl_lev=round((pnl - C.FEE_PCT) * C.LEVERAGE, 2),
                 dur_s=int(time.time() - t["opened"]), variants=var)
        await self._reply(tg, t, cards.close_reply(t))
        self.s["trades"].append({k: v for k, v in t.items() if k not in ("msgids", "msg_ids", "sim")})
        self.s["trades"] = self.s["trades"][-500:]
        if pend:
            self.s["shadows"].append({"id": t["opened"], "symbol": t["symbol"], "side": t["side"],
                                      "entry": t["entry"], "opened": t["opened"], "sim": pend})
        self.s["active"] = None
        self.save()

    def _set_variant(self, tid, name, st):
        for tr in reversed(self.s["trades"]):
            if tr.get("opened") == tid:
                tr.setdefault("variants", {})[name] = {
                    "pnl_lev": round((st["pnl"] - C.FEE_PCT) * C.LEVERAGE, 2), "res": st["res"]}
                return

    async def _tick_active(self, t, bn, tg):
        p = bn.price.get(t["symbol"])
        if not p:
            return
        d = 1 if t["side"] == "PUMP" else -1
        g = d * (p / t["entry"] - 1) * 100
        t["mfe"] = max(t["mfe"], g)
        t["mae"] = min(t["mae"], g)
        if t.get("real_done") and not t["sim"][t["live"]]["done"]:     # birja o'zi yopgan
            ls0 = t["sim"][t["live"]]
            ls0.update(done=True, res="REAL", pnl=round(ls0["real"] + ls0["rem"] * g, 4))
            await self._close(tg, t, p)
            return
        timeout = time.time() - t["opened"] > C.MAX_TRADE_MIN * 60
        live_ev = []
        for name, st in t["sim"].items():
            ev = exits.step(st, exits.PROFILES[name], g, timeout)
            if name == t["live"]:
                live_ev = ev
        ls = t["sim"][t["live"]]
        t["tp_hit"] = ls["tp_hit"]
        t["sl"] = t["entry"] * (1 + d * ls["sl"] / 100)
        for e in live_ev:
            if e[0] == "TP":
                await self._reply(tg, t, cards.tp_reply(t, e[1]))
            elif e[0] == "BE":
                await self._reply(tg, t, cards.be_reply(t))
        if ls["done"]:
            await self._close(tg, t, p)
        else:
            if self.trader and t.get("real"):
                self._bg(self.trader.sync_sl(t, ls["sl"]))
            if live_ev:
                self.save()

    def _tick_shadow(self, sh, bn):
        p = bn.price.get(sh["symbol"])
        if not p:
            return
        d = 1 if sh["side"] == "PUMP" else -1
        g = d * (p / sh["entry"] - 1) * 100
        timeout = time.time() - sh["opened"] > C.MAX_TRADE_MIN * 60
        for name, st in list(sh["sim"].items()):
            exits.step(st, exits.PROFILES[name], g, timeout)
            if st["done"]:
                self._set_variant(sh["id"], name, st)
                del sh["sim"][name]
                self.save()
        if not sh["sim"]:
            self.s["shadows"].remove(sh)

    async def monitor(self, bn, tg):
        while True:
            await asyncio.sleep(1)
            if time.time() - bn.last_msg > 20:
                continue
            try:
                t = self.s["active"]
                if t:
                    await self._tick_active(t, bn, tg)
                for sh in list(self.s["shadows"]):
                    self._tick_shadow(sh, bn)
            except Exception:
                import logging
                logging.getLogger("tracker").exception("monitor xato")

    # ---- Hisobot ----
    def today_trades(self):
        start = cards.local_now().replace(hour=0, minute=0, second=0, microsecond=0)
        start_ts = time.time() - (cards.local_now() - start).total_seconds()
        return [t for t in self.s["trades"] if t["closed"] >= start_ts]

    async def send_report(self, tg):
        today = cards.local_now().strftime("%Y-%m-%d")
        if self.s["last_report"] == today:
            return
        await tg.send(cards.daily_report(self.today_trades()))
        self.s["last_report"] = today
        if C.CLEAN_CHAT:
            keep = set()
            if self.s["active"]:
                keep = {tuple(x) for x in self.s["active"].get("msgids", [])}
            for chat, mid in self.s["msgs"]:
                if (chat, mid) not in keep:
                    await tg.delete(chat, mid)
                    await asyncio.sleep(0.05)
            self.s["msgs"] = [m for m in self.s["msgs"] if tuple(m) in keep]
        self.save()
