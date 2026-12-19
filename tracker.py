"""Faol signal holati, TP/SL kuzatuvi va statistika."""
import asyncio
import json
import os
import time

import cards
import config as C


class Tracker:
    def __init__(self):
        os.makedirs(C.DATA_DIR, exist_ok=True)
        self.path = os.path.join(C.DATA_DIR, "state.json")
        self.s = {"active": None, "trades": [], "msgs": [], "cooldown": {}, "last_report": "", "subs": []}
        try:
            with open(self.path) as f:
                self.s.update(json.load(f))
        except Exception:
            pass
        self.s["msgs"] = [m for m in self.s["msgs"] if isinstance(m, list)]

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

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

    async def _reply(self, tg, t, text):
        ids = await tg.send(text, reply_to=t.get("msg_ids"))
        for c, m in ids.items():
            t["msgids"].append([c, m])
            self.s["msgs"].append([c, m])

    async def _close(self, tg, t, result, price):
        d = 1 if t["side"] == "PUMP" else -1
        split = C.TP_SPLIT
        pnl = 0.0
        done = 0.0
        for i in range(t["tp_hit"]):
            pnl += split[i] * d * (t["tps"][i] / t["entry"] - 1) * 100
            done += split[i]
        pnl += (1 - done) * d * (price / t["entry"] - 1) * 100
        t.update(result=result, exit=price, closed=time.time(),
                 pnl_pct=round(pnl, 3), pnl_lev=round((pnl - C.FEE_PCT) * C.LEVERAGE, 2),
                 dur_s=int(time.time() - t["opened"]))
        await self._reply(tg, t, cards.close_reply(t))
        self.s["trades"].append({k: v for k, v in t.items() if k not in ("msgids", "msg_ids")})
        self.s["trades"] = self.s["trades"][-500:]
        self.s["active"] = None
        self.save()

    async def monitor(self, bn, tg):
        while True:
            await asyncio.sleep(1)
            t = self.s["active"]
            if not t:
                continue
            p = bn.price.get(t["symbol"])
            if not p or time.time() - bn.last_msg > 20:
                continue
            d = 1 if t["side"] == "PUMP" else -1
            g = d * (p / t["entry"] - 1) * 100
            t["mfe"] = max(t["mfe"], g)
            t["mae"] = min(t["mae"], g)

            if d * (p - t["sl"]) <= 0:
                await self._close(tg, t, "SL" if t["tp_hit"] == 0 else "TRAIL", p)
                continue

            changed = False
            while t["tp_hit"] < len(t["tps"]) and d * (p - t["tps"][t["tp_hit"]]) >= 0:
                i = t["tp_hit"]
                t["tp_hit"] += 1
                if i == 0:
                    t["sl"] = t["entry"]
                elif i == 1:
                    t["sl"] = t["tps"][0]
                await self._reply(tg, t, cards.tp_reply(t, i))
                changed = True
            if t["tp_hit"] >= len(t["tps"]):
                await self._close(tg, t, "TP3", p)
                continue
            if time.time() - t["opened"] > C.MAX_TRADE_MIN * 60:
                await self._close(tg, t, "TIMEOUT", p)
                continue
            if changed:
                self.save()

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
