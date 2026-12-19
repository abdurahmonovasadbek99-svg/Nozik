"""Binance (asosiy) va Bybit/OKX (solishtirish uchun) narx oqimlari."""
import asyncio
import json
import logging
import time
from collections import deque

import aiohttp

import config as C

log = logging.getLogger("feeds")


class Series:
    """(vaqt, narx) tarixi; oynadagi o'zgarishni % da beradi."""

    def __init__(self, maxlen=700):
        self.d = deque(maxlen=maxlen)

    def add(self, ts, p):
        self.d.append((ts, p))

    def last(self):
        return self.d[-1] if self.d else None

    def change(self, window):
        if len(self.d) < 2:
            return None
        lt, lp = self.d[-1]
        if time.time() - lt > 45:
            return None
        target = lt - window
        ref = None
        for ts, p in reversed(self.d):
            if ts <= target:
                ref = p
                break
        if ref is None:
            ts0, p0 = self.d[0]
            if lt - ts0 >= window * 0.7:
                ref = p0
            else:
                return None
        return (lp / ref - 1) * 100


class Binance:
    def __init__(self, session):
        self.session = session
        self.price = {}
        self.qvol = {}
        self.series = {}
        self.funding = {}
        self.last_msg = 0.0

    # ---------- WebSocket ----------
    def _on(self, data):
        if isinstance(data, dict):
            data = data.get("data", [])
        now = time.time()
        self.last_msg = now
        for t in data:
            s = t.get("s", "")
            if not s.endswith("USDT"):
                continue
            p = float(t["c"])
            self.price[s] = p
            self.qvol[s] = float(t["q"])
            ser = self.series.get(s)
            if ser is None:
                ser = self.series[s] = Series()
            ser.add(now, p)

    async def run_ws(self):
        i = 0
        while True:
            url = C.WS_URLS[i % len(C.WS_URLS)]
            try:
                async with self.session.ws_connect(
                    url, heartbeat=20, receive_timeout=40, max_msg_size=0
                ) as ws:
                    log.info("Binance WS ulandi: %s", url)
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            self._on(json.loads(msg.data))
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except Exception as e:
                log.warning("WS xato (%s): %s", url, e)
            i += 1
            await asyncio.sleep(3)

    # ---------- REST ----------
    async def klines(self, symbol, limit=40):
        url = f"{C.BINANCE_REST}/fapi/v1/klines"
        try:
            async with self.session.get(
                url, params={"symbol": symbol, "interval": "1m", "limit": limit},
                timeout=aiohttp.ClientTimeout(total=6),
            ) as r:
                if r.status != 200:
                    return None
                return await r.json()
        except Exception as e:
            log.debug("klines xato %s: %s", symbol, e)
            return None

    async def run_funding(self):
        url = f"{C.BINANCE_REST}/fapi/v1/premiumIndex"
        while True:
            try:
                async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status == 200:
                        for it in await r.json():
                            self.funding[it["symbol"]] = float(it["lastFundingRate"]) * 100
            except Exception as e:
                log.debug("funding xato: %s", e)
            await asyncio.sleep(60)


class Exchanges:
    """Bybit va OKX perpetual narxlarini so'rab turadi va Binance bilan solishtiradi."""

    def __init__(self, session):
        self.session = session
        self.series = {n: {} for n in C.COMPARE_EXCHANGES}
        self.ok = {n: False for n in C.COMPARE_EXCHANGES}

    def _add(self, name, sym, price):
        ser = self.series[name].get(sym)
        if ser is None:
            ser = self.series[name][sym] = Series(maxlen=160)
        ser.add(time.time(), price)

    async def _bybit(self):
        url = "https://api.bybit.com/v5/market/tickers"
        async with self.session.get(url, params={"category": "linear"},
                                    timeout=aiohttp.ClientTimeout(total=8)) as r:
            j = await r.json()
        for it in j["result"]["list"]:
            if it["symbol"].endswith("USDT"):
                self._add("bybit", it["symbol"], float(it["lastPrice"]))

    async def _okx(self):
        url = "https://www.okx.com/api/v5/market/tickers"
        async with self.session.get(url, params={"instType": "SWAP"},
                                    timeout=aiohttp.ClientTimeout(total=8)) as r:
            j = await r.json()
        for it in j["data"]:
            if it["instId"].endswith("-USDT-SWAP"):
                sym = it["instId"].replace("-SWAP", "").replace("-", "")
                self._add("okx", sym, float(it["last"]))

    async def run(self):
        fns = {"bybit": self._bybit, "okx": self._okx}
        while True:
            for name in C.COMPARE_EXCHANGES:
                fn = fns.get(name)
                if not fn:
                    continue
                try:
                    await fn()
                    self.ok[name] = True
                except Exception as e:
                    self.ok[name] = False
                    log.debug("%s xato: %s", name, e)
            await asyncio.sleep(C.EXCH_POLL)

    def compare(self, symbol, side, bn_move, bn_price):
        """Binance harakatini boshqa birjalar bilan solishtiradi."""
        d = 1 if side == "PUMP" else -1
        rows = [("Binance", bn_move, bn_price, None)]
        confirms = 0
        opposite = 0
        lead_gap = 0.0
        for name in C.COMPARE_EXCHANGES:
            ser = self.series.get(name, {}).get(symbol)
            last = ser.last() if ser else None
            if not ser or not last or time.time() - last[0] > 30:
                rows.append((name.capitalize() if name != "okx" else "OKX", None, None, None))
                continue
            mv = ser.change(180)
            px = last[1]
            conf = None
            if mv is not None:
                if d * mv >= 0.4 * abs(bn_move):
                    conf = True
                    confirms += 1
                elif d * mv < -0.5:
                    conf = False
                    opposite += 1
            gap = d * (px / bn_price - 1) * 100     # >0: boshqa birja "oldinda"
            lead_gap = max(lead_gap, gap)
            rows.append((name.capitalize() if name != "okx" else "OKX", mv, px, conf))
        return {"rows": rows, "confirms": confirms, "opposite": opposite,
                "lag": lead_gap if lead_gap >= 0.3 else 0.0}
