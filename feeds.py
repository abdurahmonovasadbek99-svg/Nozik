"""Bybit (asosiy: signal ma'lumotlari) va OKX/Gate (solishtirish) oqimlari."""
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


class Market:
    def __init__(self, session):
        self.session = session
        self.price = {}
        self.qvol = {}
        self.series = {}
        self.funding = {}
        self.last_msg = 0.0

    # ---------- Bybit: barcha narxlar bitta so'rovda ----------
    def _on(self, rows):
        now = time.time()
        for t in rows:
            s = t.get("symbol", "")
            if not s.endswith("USDT") or not t.get("lastPrice"):
                continue
            p = float(t["lastPrice"])
            self.price[s] = p
            self.qvol[s] = float(t.get("turnover24h") or 0)
            if t.get("fundingRate"):
                self.funding[s] = float(t["fundingRate"]) * 100
            if s not in self.series:
                self.series[s] = Series()
            self.series[s].add(now, p)
        self.last_msg = now

    async def run_ws(self):
        while True:
            pause = C.TICK_POLL
            j, err = await self._get(f"{C.BYBIT_REST}/v5/market/tickers", {"category": "linear"})
            if j and j.get("retCode") == 0:
                self._on(j["result"]["list"])
            else:
                err = err or (j or {}).get("retMsg")
                log.warning("Bybit tickers: %s", err)
                pause = 600 if "403" in str(err) else 10      # 403: IP limit/blok
            await asyncio.sleep(pause)

    async def klines(self, symbol, limit=40):
        j, err = await self._get(f"{C.BYBIT_REST}/v5/market/kline",
                                 {"category": "linear", "symbol": symbol, "interval": "1", "limit": limit})
        if not j or j.get("retCode") != 0:
            log.warning("klines %s: %s", symbol, err or (j or {}).get("retMsg"))
            return None
        # Bybit yangidan eskiga beradi; strategy.py formati: k[7] = USDT hajmi
        return [[k[0], k[1], k[2], k[3], k[4], k[5], 0, k[6]] for k in reversed(j["result"]["list"])]

    async def _get(self, url, params):
        try:
            async with self.session.get(url, params=params,
                                        timeout=aiohttp.ClientTimeout(total=6)) as r:
                if r.status == 200:
                    return await r.json(content_type=None), None
                body = (await r.text())[:100].replace("\n", " ")
                return None, f"HTTP {r.status} {body}"
        except Exception as e:
            return None, f"{type(e).__name__}: {e}"

    async def _oi_bybit(self, symbol):
        j, err = await self._get("https://api.bybit.com/v5/market/open-interest",
                                 {"category": "linear", "symbol": symbol,
                                  "intervalTime": "5min", "limit": 5})
        if not j:
            return None, err
        lst = (j.get("result") or {}).get("list") or []
        h = [float(x["openInterest"]) for x in reversed(lst)]      # eskidan yangiga
        if len(h) < 4 or h[-1] <= 0 or h[-2] <= 0 or h[-4] <= 0:
            return None, "Bybit tarixi qisqa/bo'sh"
        price = self.price.get(symbol)
        return {"chg5": (h[-1] / h[-2] - 1) * 100, "chg15": (h[-1] / h[-4] - 1) * 100,
                "value": h[-1] * price if price else None}, None

    async def _oi_gate(self, symbol):
        j, err = await self._get("https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
                                 {"contract": symbol[:-4] + "_USDT", "interval": "5m", "limit": 5})
        if not j or not isinstance(j, list):
            return None, err or "Gate javobi bo'sh"
        j = sorted(j, key=lambda x: x.get("time", 0))
        h = [float(x["open_interest"]) for x in j]
        if len(h) < 4 or h[-1] <= 0 or h[-2] <= 0 or h[-4] <= 0:
            return None, "Gate tarixi qisqa/bo'sh"
        usd = j[-1].get("open_interest_usd")
        return {"chg5": (h[-1] / h[-2] - 1) * 100, "chg15": (h[-1] / h[-4] - 1) * 100,
                "value": float(usd) if usd else None}, None

    async def oi(self, symbol):
        """OI: avval Bybit, bo'lmasa Gate."""
        errs = []
        for label, fn in (("Bybit", self._oi_bybit), ("Gate", self._oi_gate)):
            try:
                res, err = await fn(symbol)
            except Exception as e:
                res, err = None, f"{type(e).__name__}: {e}"
            if res:
                res.update(err=None, src=label)
                return res
            errs.append(f"{label}: {err}")
        return {"chg5": None, "chg15": None, "value": None, "src": "Bybit", "err": "; ".join(errs)}


class Exchanges:
    """Bybit va OKX perpetual narxlarini so'rab turadi va Binance bilan solishtiradi."""

    def __init__(self, session):
        self.session = session
        self.series = {n: {} for n in C.COMPARE_EXCHANGES}
        self.vol = {n: {} for n in C.COMPARE_EXCHANGES}      # 24s hajm, USDT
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
                self.vol["bybit"][it["symbol"]] = float(it.get("turnover24h") or 0)

    async def _okx(self):
        url = "https://www.okx.com/api/v5/market/tickers"
        async with self.session.get(url, params={"instType": "SWAP"},
                                    timeout=aiohttp.ClientTimeout(total=8)) as r:
            j = await r.json()
        for it in j["data"]:
            if it["instId"].endswith("-USDT-SWAP"):
                sym = it["instId"].replace("-SWAP", "").replace("-", "")
                last = float(it["last"])
                self._add("okx", sym, last)
                # OKX perpetual: volCcy24h - bazaviy coin miqdori, USDT ga ko'paytiramiz
                self.vol["okx"][sym] = float(it.get("volCcy24h") or 0) * last

    async def _gate(self):
        url = "https://api.gateio.ws/api/v4/futures/usdt/tickers"
        async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as r:
            j = await r.json()
        for it in j:
            sym = it["contract"].replace("_", "")
            if sym.endswith("USDT"):
                self._add("gate", sym, float(it["last"]))
                self.vol["gate"][sym] = float(it.get("volume_24h_quote") or 0)

    async def run(self):
        fns = {"bybit": self._bybit, "okx": self._okx, "gate": self._gate}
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

    def compare(self, symbol, side, bn_move, bn_price, bn_vol=0.0):
        """Binance harakatini boshqa birjalar bilan solishtiradi."""
        d = 1 if side == "PUMP" else -1
        rows = [("Bybit", bn_move, bn_price, None, bn_vol)]
        total_vol = bn_vol
        confirms = 0
        opposite = 0
        lead_gap = 0.0
        for name in C.COMPARE_EXCHANGES:
            ser = self.series.get(name, {}).get(symbol)
            last = ser.last() if ser else None
            if not ser or not last or time.time() - last[0] > 30:
                rows.append((C.EX_NAMES.get(name, name), None, None, None, None))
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
            vol = self.vol.get(name, {}).get(symbol)
            if vol:
                total_vol += vol
            rows.append((C.EX_NAMES.get(name, name), mv, px, conf, vol))
        return {"rows": rows, "confirms": confirms, "opposite": opposite,
                "lag": lead_gap if lead_gap >= 0.3 else 0.0,
                "total_vol": total_vol,
                "bn_share": (bn_vol / total_vol * 100) if total_vol > 0 else 0.0}
