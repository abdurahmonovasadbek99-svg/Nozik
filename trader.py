"""Binance USDⓈ-M Futures avto-savdo moduli (faqat aiohttp).

Himoya tamoyillari:
  * standart O'CHIQ (TRADING_ENABLED=0) va TESTNET; real pul uchun LIVE_CONFIRM=YES shart
  * pozitsiya ochilgach DARHOL stop qo'yiladi; stop qo'yilmasa pozitsiya shu zahoti yopiladi
  * stop va TP birjaning o'zida turadi - bot/Render o'chsa ham pozitsiya himoyada
  * bitta savdoda yo'qotish = depozitning RISK_PCT %i; leverage stopga qarab avto tanlanadi
    (likvidatsiya stopdan kamida LIQ_SAFETY baravar uzoqda); izolyatsiyalangan marja
  * kunlik zarar limiti, ketma-ket zarar limiti, /pause /resume /closeall
  * bot qayta ishga tushsa: ochiq pozitsiya va stop birjadan tekshiriladi (stop yo'q = yopiladi)
  * hech qanday yechib olish (withdraw) funksiyasi yo'q
"""
import asyncio
import hashlib
import hmac
import json
import re
import logging
import base64
import math
import os
import time
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from urllib.parse import quote, urlencode

import aiohttp

import config as C
import exits
import symbols

log = logging.getLogger("trader")
D0 = Decimal(0)


class BinanceError(Exception):
    def __init__(self, code, msg, status=0):
        super().__init__(f"{code}: {msg}")
        self.code, self.msg, self.status = code, msg, status


def _dec(x):
    return Decimal(str(x))


def _q(x, step, mode=ROUND_DOWN):
    """x ni step ning karraligiga yaxlitlaydi."""
    return (x / step).to_integral_value(rounding=mode) * step


def _s(x):
    return format(x.normalize(), "f") if isinstance(x, Decimal) else str(x)


def split_qty(qty, fracs, step, minq):
    """Hajmni TP'lar bo'yicha bo'ladi. minQty dan kichik bo'laklar qo'shni bo'lakka qo'shiladi.
    Qaytaradi: [(tp_indeks, hajm), ...]"""
    qs, left = [], qty
    full = sum(fracs) >= 0.999                      # yig'indi 100% bo'lsa oxirgisi qoldiqni oladi
    for i, f in enumerate(fracs):
        q = left if (full and i == len(fracs) - 1) else _q(qty * _dec(f), step)
        qs.append(q)
        left -= q
    res, carry = [], D0
    for i, q in enumerate(qs):
        q += carry
        carry = D0
        if q < minq:
            carry = q
            continue
        res.append([i, q])
    if carry > 0 and res:
        res[-1][1] += carry
    if not res and qty >= minq:
        res = [[0, qty]]
    return [(i, q) for i, q in res]


def plan_size(sl_pct, eq, avail, price, inf):
    """Hajm va leverage'ni hisoblaydi. Qaytaradi (qty, lev, notional, loss_usd) yoki (None, sabab)."""
    loss_pct = sl_pct + C.FEE_PCT + 0.05                    # stop + komissiya + sirpanish zaxirasi
    risk_usd = eq * C.RISK_PCT / 100
    notional = risk_usd / (loss_pct / 100)
    lev_safe = int(100 / (sl_pct * C.LIQ_SAFETY))           # likvidatsiya stopdan LIQ_SAFETY marta uzoq
    lev_safe = max(1, min(lev_safe, C.MAX_LEVERAGE))
    margin_cap = min(avail, eq) * C.MAX_MARGIN_PCT / 100
    notional = min(notional, margin_cap * lev_safe)
    min_not = max(inf["min_notional"], Decimal(5)) * Decimal("1.1")
    if _dec(notional) < min_not:
        need = float(min_not)
        # minimal hajmga ko'tarish faqat risk 2 baravardan oshmasa va marja yetsa
        if need * loss_pct / 100 <= risk_usd * 2 and need <= margin_cap * lev_safe:
            notional = need
        else:
            return None, f"минимальный размер ордера ${need:.1f} не вписывается в риск/депозит"
    qty = _q(_dec(notional) / _dec(price), inf["step"])
    if qty < inf["min_qty"] or qty * _dec(price) < inf["min_notional"]:
        return None, "размер позиции меньше минимального лота"
    notional = float(qty) * price
    lev = max(C.MIN_LEVERAGE, math.ceil(notional / margin_cap))
    lev = min(lev, lev_safe)
    return (qty, lev, notional, notional * loss_pct / 100), None


class Trader:
    def __init__(self, session, bn):
        self.s, self.bn = session, bn
        self.tr = None                  # Tracker (main.py'da ulanadi)
        self.tg = None                  # Telegram
        self.base = C.TRADE_REST
        self.offset = 0
        self.inf, self.inf_ts = {}, 0.0
        self.lock = asyncio.Lock()
        self.real = None                # ochiq real savdo
        self.blocked = ""               # nomaʼlum/yetim pozitsiya bor - yangi kirish yo'q
        self.acct_ok = False
        self.path = os.path.join(C.DATA_DIR, "trader.json")
        self.signer, self.signer_err = None, ""
        if C.PRIVATE_KEY:
            try:
                self.signer = self._load_ed25519(C.PRIVATE_KEY)
            except Exception as e:
                self.signer_err = f"BINANCE_PRIVATE_KEY не читается: {e}"
                log.error(self.signer_err)
        self.st = {"day": "", "day_pnl": 0.0, "day_eq": 0.0, "streak": 0, "paused": False, "why": ""}
        try:
            with open(self.path) as f:
                self.st.update(json.load(f))
        except Exception:
            pass

    # ------------------------------------------------------------------ imzo (HMAC yoki Ed25519)
    @staticmethod
    def _load_ed25519(text):
        """PEM (haqiqiy yoki \\n bilan) yoki faqat base64 tanasi (sarlavhasiz, bir qatorda) qabul qilinadi."""
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        t = text.replace("\\n", "\n").strip().strip('"').strip("'")
        if "BEGIN" not in t:
            body = "".join(t.split())
            t = "-----BEGIN PRIVATE KEY-----\n" + "\n".join(body[i:i + 64] for i in range(0, len(body), 64)) \
                + "\n-----END PRIVATE KEY-----\n"
        key = load_pem_private_key(t.encode(), password=None)
        if key.__class__.__name__ != "Ed25519PrivateKey":
            raise ValueError("это не Ed25519 ключ")
        return key

    def _sign(self, payload):
        if self.signer:
            sig = base64.b64encode(self.signer.sign(payload.encode())).decode()
            return quote(sig, safe="")                      # +, /, = URL ichida kodlanishi shart
        return hmac.new(C.API_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()

    @property
    def has_creds(self):
        return bool(C.API_KEY and (self.signer or C.API_SECRET))

    # ------------------------------------------------------------------ holat
    @property
    def ready(self):
        if not (C.TRADING_ENABLED and self.has_creds):
            return False
        return C.BINANCE_TESTNET or C.LIVE_CONFIRM == "YES"

    def mode(self):
        return "TESTNET (soxta pul)" if C.BINANCE_TESTNET else "REAL (haqiqiy pul)"

    def _save(self):
        try:
            os.makedirs(C.DATA_DIR, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.st, f)
            os.replace(tmp, self.path)
        except Exception:
            log.exception("trader holati saqlanmadi")

    def _today(self):
        return time.strftime("%Y-%m-%d", time.gmtime(time.time() + C.TZ_OFFSET * 3600))

    async def _say(self, t, text):
        """Xabar signalga javob sifatida (t bo'lsa), aks holda umumiy."""
        try:
            if t is not None and self.tr is not None and t.get("msg_ids"):
                await self.tr._reply(self.tg, t, text)
            else:
                await self.tg.send(text)
        except Exception:
            log.exception("telegram xabar xato")

    # ------------------------------------------------------------------ HTTP
    ban_until = 0.0

    def banned(self):
        return time.time() < self.ban_until

    def ban_text(self):
        until = time.gmtime(self.ban_until + C.TZ_OFFSET * 3600)
        return "Binance заблокировал IP до " + time.strftime("%d.%m %H:%M", until)

    async def _req(self, method, path, params=None, signed=True, _retry=True):
        if self.banned():                       # blok paytida so'rov YUBORILMAYDI
            raise BinanceError(-1003, self.ban_text(), 418)
        params = dict(params or {})
        if signed:
            params["timestamp"] = int(time.time() * 1000 + self.offset)
            params["recvWindow"] = 5000
            q = urlencode(params)
            q += "&signature=" + self._sign(q)
        else:
            q = urlencode(params)
        url = self.base + path + (("?" + q) if q else "")
        async with self.s.request(method, url, headers={"X-MBX-APIKEY": C.API_KEY},
                                  timeout=aiohttp.ClientTimeout(total=10)) as r:
            status, txt = r.status, await r.text()
            retry_after = r.headers.get("Retry-After")
        try:
            j = json.loads(txt)
        except Exception:
            j = {"code": -status, "msg": txt[:200]}
        if status != 200 or (isinstance(j, dict) and isinstance(j.get("code"), int) and j["code"] < 0):
            code = j.get("code", -status) if isinstance(j, dict) else -status
            if status in (418, 429) or code == -1003:
                m = re.search(r"until (\d{13})", txt)
                self.ban_until = int(m.group(1)) / 1000 if m else time.time() + float(retry_after or 120)
            if code == -1021 and _retry:                    # vaqt siljishi
                await self._sync_time()
                return await self._req(method, path, params, signed, _retry=False)
            raise BinanceError(code, (j.get("msg") if isinstance(j, dict) else txt)[:200], status)
        return j

    async def _sync_time(self):
        j = await self._req("GET", "/fapi/v1/time", signed=False)
        self.offset = j["serverTime"] - int(time.time() * 1000)

    async def _first(self, method, paths, params=None):
        """Bir nechta versiyali endpoint: birinchisi ishlamasa keyingisini sinaydi."""
        err = None
        for p in paths:
            try:
                return await self._req(method, p, params)
            except BinanceError as e:
                err = e
                if e.status not in (404, 400) or e.code in (-2015, -1022, -2014):
                    raise
        raise err

    # ------------------------------------------------------------------ birja ma'lumotlari
    async def _load_info(self, force=False):
        if self.inf and not force and time.time() - self.inf_ts < 6 * 3600:
            return
        j = await self._req("GET", "/fapi/v1/exchangeInfo", signed=False)
        out = {}
        for x in j["symbols"]:
            if x.get("contractType") != "PERPETUAL" or x.get("quoteAsset") != "USDT" or x.get("status") != "TRADING":
                continue
            f = {y["filterType"]: y for y in x["filters"]}
            try:
                mn = f.get("MIN_NOTIONAL", {}).get("notional") or f.get("MIN_NOTIONAL", {}).get("minNotional") or "5"
                out[x["symbol"]] = {
                    "tick": _dec(f["PRICE_FILTER"]["tickSize"]),
                    "step": _dec(f["LOT_SIZE"]["stepSize"]),
                    "min_qty": _dec(f["LOT_SIZE"]["minQty"]),
                    "min_notional": _dec(mn),
                }
            except KeyError:
                continue
        self.inf, self.inf_ts = out, time.time()

    async def _equity(self):
        j = await self._first("GET", ["/fapi/v3/balance", "/fapi/v2/balance"])
        for a in j:
            if a["asset"] == "USDT":
                return float(a.get("balance", 0)), float(a.get("availableBalance", 0))
        return 0.0, 0.0

    async def _positions(self, sym=None):
        p = {"symbol": sym} if sym else None
        j = await self._first("GET", ["/fapi/v3/positionRisk", "/fapi/v2/positionRisk"], p)
        return [x for x in j if abs(float(x.get("positionAmt", 0))) > 0]

    async def _book(self, sym):
        j = await self._req("GET", "/fapi/v1/ticker/bookTicker", {"symbol": sym}, signed=False)
        return float(j["bidPrice"]), float(j["askPrice"])

    async def _algo_open(self, sym):
        j = await self._req("GET", "/fapi/v1/openAlgoOrders", {"symbol": sym})
        return j.get("orders", []) if isinstance(j, dict) else j

    async def _cancel_all(self, sym):
        for path in ("/fapi/v1/allOpenOrders", "/fapi/v1/algoOpenOrders"):
            try:
                await self._req("DELETE", path, {"symbol": sym})
            except BinanceError as e:
                log.warning("cancel %s: %s", path, e)

    async def _prepare_account(self):
        """Bir tomonlama (one-way) rejim, single-asset marja. Ochiq pozitsiya bo'lsa o'zgartirilmaydi."""
        if self.acct_ok:
            return None
        try:
            if (await self._req("GET", "/fapi/v1/positionSide/dual")).get("dualSidePosition"):
                await self._req("POST", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"})
            if (await self._req("GET", "/fapi/v1/multiAssetsMargin")).get("multiAssetsMargin"):
                await self._req("POST", "/fapi/v1/multiAssetsMargin", {"multiAssetsMargin": "false"})
        except BinanceError as e:
            return f"не удалось настроить режим аккаунта (Hedge/Multi-Assets): {e}"
        self.acct_ok = True
        return None

    # ------------------------------------------------------------------ yordamchi ordenlar
    async def _market_close(self, sym, qty, side_now):
        """Pozitsiyani market (reduceOnly) bilan yopish. side_now - pozitsiya tomoni: BUY=long."""
        opp = "SELL" if side_now == "BUY" else "BUY"
        for i in range(3):
            try:
                return await self._req("POST", "/fapi/v1/order", {
                    "symbol": sym, "side": opp, "type": "MARKET", "quantity": _s(qty),
                    "reduceOnly": "true", "newOrderRespType": "RESULT"})
            except BinanceError as e:
                log.error("market close xato (%s): %s", i + 1, e)
                if e.code == -2022:                 # reduceOnly rad etildi: pozitsiya allaqachon yo'q
                    return None
                await asyncio.sleep(0.5)
        return None

    async def _place_stop(self, sym, side_now, qty, trigger, inf):
        """Stop-market (Algo Order API, reduceOnly, miqdor bo'yicha). Qaytaradi algoId."""
        opp = "SELL" if side_now == "BUY" else "BUY"
        mode = ROUND_DOWN if side_now == "BUY" else ROUND_UP
        trig = _q(_dec(trigger), inf["tick"], mode)
        j = await self._req("POST", "/fapi/v1/algoOrder", {
            "algoType": "CONDITIONAL", "symbol": sym, "side": opp, "type": "STOP_MARKET",
            "quantity": _s(qty), "triggerPrice": _s(trig), "workingType": "CONTRACT_PRICE",
            "reduceOnly": "true", "priceProtect": "FALSE"})
        return j.get("algoId"), float(trig)

    async def _cancel_algo(self, algo_id):
        try:
            await self._req("DELETE", "/fapi/v1/algoOrder", {"algoId": algo_id})
        except BinanceError as e:
            log.warning("algo cancel %s: %s", algo_id, e)

    async def _emergency(self, sym, why, t=None):
        """Eng oxirgi chora: barcha ordenlarni bekor qilib, pozitsiyani yopish."""
        log.error("EMERGENCY %s: %s", sym, why)
        try:
            await self._cancel_all(sym)
            for p in await self._positions(sym):
                amt = float(p["positionAmt"])
                await self._market_close(sym, abs(_dec(p["positionAmt"])), "BUY" if amt > 0 else "SELL")
        except Exception:
            log.exception("emergency close xato")
        self.real = None
        await self._say(t, f"🚨 <b>Аварийное закрытие</b> #{sym.replace('USDT', '')}\nПричина: {why}\n"
                           f"Проверьте позицию на бирже.")

    # ------------------------------------------------------------------ kirish
    async def on_signal(self, t):
        if not self.ready:
            return
        async with self.lock:
            if self.banned():
                return await self._skip(t, self.ban_text())
            try:
                await self._open(t)
            except Exception as e:
                log.exception("kirish xato")
                try:
                    await self._emergency(t.get("bsym", t["symbol"]), f"ошибка входа: {e}", t)
                except Exception:
                    log.exception("emergency xato")

    async def _skip(self, t, why):
        log.info("avto-kirish o'tkazib yuborildi %s: %s", t["symbol"], why)
        await self._say(t, f"⏭ <b>Авто-вход пропущен</b>: {why}")

    async def _open(self, t):
        sym = t["symbol"]
        d = 1 if t["side"] == "PUMP" else -1
        side = "BUY" if d == 1 else "SELL"
        if t.get("mode") not in C.LIVE_MODES:            # tahlil: 5m rejim real savdoda zarar bergan
            log.info("avto-kirish yo'q %s: %s rejim LIVE_MODES da emas", sym, t.get("mode"))
            return
        if self.real or self.blocked:
            return await self._skip(t, self.blocked or "уже есть открытая сделка")

        eq, avail = await self._equity()
        if self.st["day"] != self._today():              # yangi kun: limitlar yangilanadi
            self.st.update(day=self._today(), day_pnl=0.0, day_eq=eq)
            if self.st["why"] == "дневной лимит убытка":
                self.st.update(paused=False, why="")
            self._save()
        if self.st["paused"]:
            return await self._skip(t, f"торговля на паузе ({self.st['why']})")
        if eq < C.MIN_EQUITY:
            return await self._skip(t, f"баланс ${eq:.2f} ниже минимума ${C.MIN_EQUITY:.0f}")
        if self.bn.qvol.get(t["symbol"], 0) < C.LIVE_MIN_VOL:
            return await self._skip(t, "низкий объём для реальной торговли")

        await self._load_info()
        m = symbols.to_binance(t["symbol"], self.inf)
        if not m:
            return await self._skip(t, "монеты нет на Binance Futures")
        sym, ratio = m                              # bundan keyin faqat Binance nomi
        t["bsym"] = sym
        inf = self.inf.get(sym)
        if not inf:
            return await self._skip(t, "нет на фьючерсах биржи или не торгуется")
        if await self._positions():
            return await self._skip(t, "на аккаунте уже есть открытая позиция")
        bad = await self._prepare_account()
        if bad:
            return await self._skip(t, bad)

        bid, ask = await self._book(sym)
        if bid <= 0 or ask <= 0:
            return await self._skip(t, "нет котировок")
        spread = (ask / bid - 1) * 100
        if spread > C.MAX_SPREAD_PCT:
            return await self._skip(t, f"широкий спред {spread:.2f}%")
        ref = ask if d == 1 else bid
        if not C.BINANCE_TESTNET:                        # testnet'da narxlar boshqacha bo'ladi
            expected = t["entry"] * ratio
            if abs(ref / expected - 1) > 0.03:      # bir xil nomli boshqa coin bo'lishi mumkin
                return await self._skip(t, "цены Bybit и Binance не совпадают")
            drift = d * (ref / expected - 1) * 100
            if drift > C.MAX_DRIFT_PCT:
                return await self._skip(t, f"цена ушла {drift:.2f}% — вход поздний")

        plan, why = plan_size(t["sl_pct"], eq, avail, ref, inf)
        if not plan:
            return await self._skip(t, why)
        qty, lev, notional, loss_usd = plan

        # izolyatsiyalangan marja + leverage (xato bo'lsa - kirmaymiz)
        try:
            await self._req("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"})
        except BinanceError as e:
            if e.code != -4046:                           # -4046: allaqachon ISOLATED
                return await self._skip(t, f"не удалось включить изолированную маржу: {e}")
        set_lev = None
        for L in range(lev, max(0, lev - 8), -1):
            try:
                await self._req("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": L})
                set_lev = L
                break
            except BinanceError as e:
                if e.code != -4028:
                    return await self._skip(t, f"не удалось выставить плечо: {e}")
        if not set_lev:
            return await self._skip(t, "плечо не принято биржей")
        margin_cap = min(avail, eq) * C.MAX_MARGIN_PCT / 100
        max_qty = _q(_dec(margin_cap * set_lev / ref), inf["step"])
        if max_qty < qty:                                 # leverage past qolgan bo'lsa hajm kamayadi
            qty = max_qty
            if qty < inf["min_qty"] or qty * _dec(ref) < inf["min_notional"]:
                return await self._skip(t, f"при плече x{set_lev} размер не проходит минимум")

        # IOC limit: sirpanish chegarasi bor, to'ldirilmagan qismi bekor bo'ladi
        slip = C.ENTRY_SLIP_PCT / 100
        px = _q(_dec(ref * (1 + d * slip)), inf["tick"], ROUND_UP if d == 1 else ROUND_DOWN)
        try:
            await self._req("POST", "/fapi/v1/order", {
                "symbol": sym, "side": side, "type": "LIMIT", "timeInForce": "IOC",
                "quantity": _s(qty), "price": _s(px), "newOrderRespType": "RESULT"})
        except (asyncio.TimeoutError, aiohttp.ClientError):
            log.warning("kirish javobi kelmadi - pozitsiya tekshiriladi")
        except BinanceError as e:
            return await self._skip(t, f"вход отклонён биржей: {e}")

        # haqiqiy holat birjadan olinadi (javob yo'qolgan bo'lishi mumkin)
        await asyncio.sleep(0.3)
        pos = await self._positions(sym)
        if not pos:
            return await self._skip(t, "ордер не исполнился (цена ушла) — позиции нет")
        amt = _dec(pos[0]["positionAmt"])
        pqty = abs(amt)
        side_now = "BUY" if amt > 0 else "SELL"
        fill = float(pos[0]["entryPrice"]) or ref
        sl_g = -abs(t["sl_pct"])
        sl_px = fill * (1 + d * sl_g / 100)

        # 1) STOP - eng birinchi. Qo'yilmasa pozitsiya darhol yopiladi.
        sl_id, sl_trig = None, None
        for i in range(3):
            try:
                sl_id, sl_trig = await self._place_stop(sym, side_now, pqty, sl_px, inf)
                break
            except BinanceError as e:
                log.error("stop xato (%s): %s", i + 1, e)
                await asyncio.sleep(0.4)
        if not sl_id:
            return await self._emergency(sym, "не удалось выставить стоп-ордер", t)

        # 2) TP'lar (limit, reduceOnly) - birjada turadi
        pf = exits.PROFILES[t.get("live", exits.live_name())]
        tp_ids, tp_txt = [], []
        opp = "SELL" if side_now == "BUY" else "BUY"
        chunks = ([(len(pf["tps"]) - 1, pqty)] if pf.get("ladder")
                  else split_qty(pqty, pf["split"], inf["step"], inf["min_qty"]))
        for i, q in chunks:
            tp_px = _q(_dec(fill * (1 + d * pf["tps"][i] / 100)), inf["tick"], ROUND_HALF_UP)
            try:
                j = await self._req("POST", "/fapi/v1/order", {
                    "symbol": sym, "side": opp, "type": "LIMIT", "timeInForce": "GTC",
                    "quantity": _s(q), "price": _s(tp_px), "reduceOnly": "true"})
                tp_ids.append(j.get("orderId"))
                tp_txt.append(f"TP{i + 1} {_s(tp_px)}")
            except BinanceError as e:
                log.error("TP%s xato: %s", i + 1, e)

        self.real = {"sym": sym, "side": side_now, "d": d, "qty": pqty, "orig_qty": pqty, "entry": fill,
                     "lev": set_lev, "sl_id": sl_id, "sl_px": sl_trig, "opened": time.time(),
                     "t": t, "last_move": 0.0, "last_check": time.time(), "inf": inf}
        t["real"] = True
        margin = float(pqty) * fill / set_lev
        await self._say(t, (
            f"💼 <b>Авто-вход выполнен</b> · {self.mode()}\n"
            f"{'LONG' if d == 1 else 'SHORT'} #{sym.replace('USDT', '')} · {_s(pqty)} @ {fill:g}\n"
            f"Плечо x{set_lev} (авто) · маржа ≈ ${margin:.2f}\n"
            f"Стоп на бирже: {sl_trig:g} (риск ≈ ${loss_usd:.2f} = {C.RISK_PCT:g}% депозита)\n"
            + ("Цели на бирже: " + " · ".join(tp_txt) if tp_txt else "⚠️ Цели не выставлены — выход по стопу/боту")))

    # ------------------------------------------------------------------ boshqaruv (tracker chaqiradi)
    async def sync_sl(self, t, sl_pct):
        """Virtual stop (foizda, kirishdan) o'zgarsa birjadagi stopni ham ko'chiradi."""
        r = self.real
        if not r or r["t"] is not t or time.time() - r["last_move"] < 2:
            return
        d = r["d"]
        new_px = r["entry"] * (1 + d * sl_pct / 100)
        # faqat foydaliroq tomonga va sezilarli (>=0.05%) ko'chiriladi
        if d * (new_px - r["sl_px"]) / r["entry"] * 100 < 0.05:
            return
        async with self.lock:
            if self.real is not r:
                return
            r["last_move"] = time.time()
            await self._move_stop(r, new_px)

    async def _move_stop(self, r, new_px):
        """Avval YANGI stop qo'yiladi, keyin eskisi bekor qilinadi - oraliqda himoyasiz qolmaydi."""
        try:
            new_id, trig = await self._place_stop(r["sym"], r["side"], r["qty"], new_px, r["inf"])
        except BinanceError as e:
            if e.code == -2021:                           # stop narxga yaqin: darhol ishga tushardi
                await self._close(r, "стоп-цена достигнута")
            else:
                log.error("stop ko'chirish xato: %s", e)   # eski stop joyida qoladi - xavfsiz
            return
        old = r["sl_id"]
        r["sl_id"], r["sl_px"] = new_id, trig
        await self._cancel_algo(old)

    async def close_for(self, t, reason):
        """Virtual savdo yopildi (TP3/trail/timeout/stop): real pozitsiya ham yopiladi."""
        if not self.ready:
            return
        async with self.lock:                       # kirish tugashini kutadi (poyga bo'lmasligi uchun)
            r = self.real
            if r and r["t"] is t:
                await self._close(r, reason)

    async def _close(self, r, reason):
        sym = r["sym"]
        await self._cancel_all(sym)
        pos = await self._positions(sym)
        for p in pos:
            await self._market_close(sym, abs(_dec(p["positionAmt"])), r["side"])
        await asyncio.sleep(0.4)
        left = await self._positions(sym)
        if left:
            await self._emergency(sym, f"позиция не закрылась ({reason})", r["t"])
            return
        await self._finalize(r, reason)

    async def _finalize(self, r, reason):
        """Pozitsiya yopilgan: qoldiq ordenlarni tozalash, real PnL, limitlar."""
        sym = r["sym"]
        await self._cancel_all(sym)
        pnl = None
        try:
            j = await self._req("GET", "/fapi/v1/userTrades", {
                "symbol": sym, "startTime": int(r["opened"] * 1000) - 5000, "limit": 100})
            pnl = sum(float(x["realizedPnl"]) - (float(x["commission"]) if x.get("commissionAsset") == "USDT" else 0)
                      for x in j)
        except Exception:
            log.exception("PnL olinmadi")
        eq, _ = await self._equity()
        st = self.st
        if pnl is not None:
            st["day_pnl"] += pnl
            st["streak"] = st["streak"] + 1 if pnl < 0 else 0
        if st["day_eq"] > 0 and st["day_pnl"] <= -st["day_eq"] * C.DAILY_LOSS_PCT / 100:
            st.update(paused=True, why="дневной лимит убытка")
        elif st["streak"] >= C.MAX_LOSS_STREAK:
            st.update(paused=True, why=f"{st['streak']} убытка подряд")
        self._save()
        t = r["t"]
        t["real_done"] = {"res": "REAL", "pnl_usd": pnl}
        self.real = None
        txt = (f"💼 <b>Реальная сделка закрыта</b> · {reason}\n"
               + (f"Итог: <b>{pnl:+.3f} USDT</b> (с комиссией)\n" if pnl is not None else "Итог: не удалось получить\n")
               + f"Баланс: ${eq:.2f} · за день: {st['day_pnl']:+.3f} USDT")
        if st["paused"]:
            txt += f"\n⛔ <b>Торговля остановлена</b>: {st['why']}. Продолжить: /resume"
        await self._say(t, txt)

    # ------------------------------------------------------------------ doimiy kuzatuv
    async def _watch_once(self):
        r = self.real
        if not r:
            return
        async with self.lock:
            if self.real is not r:
                return
            pos = await self._positions(r["sym"])
            amt = abs(_dec(pos[0]["positionAmt"])) if pos else D0
            if amt == 0:                                  # birjadagi stop/TP ishladi
                await self._finalize(r, "сработал стоп/цель на бирже")
                return
            if amt < r["qty"]:                            # TP qisman bajarildi: stop hajmini moslash
                r["qty"] = amt
                await self._move_stop(r, r["sl_px"])
                await self._say(r["t"], f"🎯 Цель на бирже исполнена · остаток {_s(amt)}")
                return
            if time.time() - r["opened"] > (C.MAX_TRADE_MIN + 2) * 60:   # zaxira: tracker ishlamasa ham yopiladi
                await self._close(r, "таймаут (страховка)")
                return
            if time.time() - r["last_check"] > 20:        # stop birjada turganini tekshirish
                r["last_check"] = time.time()
                orders = await self._algo_open(r["sym"])
                if not any(o.get("orderType", o.get("type")) == "STOP_MARKET" for o in orders):
                    try:
                        r["sl_id"], r["sl_px"] = await self._place_stop(
                            r["sym"], r["side"], r["qty"], r["sl_px"], r["inf"])
                    except BinanceError:
                        await self._emergency(r["sym"], "стоп пропал и не восстановлен", r["t"])

    async def _reconcile(self):
        """Ishga tushganda: birjadagi pozitsiyalarni tekshirish."""
        for p in await self._positions():
            sym = p["symbol"]
            amt = _dec(p["positionAmt"])
            orders = await self._algo_open(sym)
            has_stop = any(o.get("orderType", o.get("type")) == "STOP_MARKET" for o in orders)
            act = self.tr.active if self.tr else None
            if not has_stop:
                await self._load_info()
                await self._emergency(sym, "после перезапуска найдена позиция без стопа", act)
                continue
            if act and act.get("bsym") == sym and self.inf.get(sym):
                d = 1 if amt > 0 else -1
                stop = next(o for o in orders if o.get("orderType", o.get("type")) == "STOP_MARKET")
                self.real = {"sym": sym, "side": "BUY" if d == 1 else "SELL", "d": d, "qty": abs(amt),
                             "orig_qty": abs(amt), "entry": float(p["entryPrice"]), "lev": int(float(p.get("leverage", 0)) or 0),
                             "sl_id": stop.get("algoId"), "sl_px": float(stop.get("triggerPrice", 0)),
                             "opened": act["opened"], "t": act, "last_move": 0.0,
                             "last_check": time.time(), "inf": self.inf[sym]}
                await self.tg.send(f"♻️ После перезапуска продолжаю вести позицию #{sym.replace('USDT', '')} (стоп на бирже на месте).")
            else:
                self.blocked = f"на бирже открыта позиция {sym} (не из этого бота) — вход заблокирован до /closeall или закрытия вручную"
                await self.tg.send(f"⚠️ На бирже найдена открытая позиция <b>{sym}</b>, стоп стоит. "
                                   f"Новые входы заблокированы. Закрыть: /closeall")

    async def run(self):
        if not C.TRADING_ENABLED:
            log.info("avto-savdo o'chiq (TRADING_ENABLED=0)")
            return
        if self.signer_err:
            await self.tg.send(f"❌ {self.signer_err}\nПроверьте значение (Ed25519, одной строкой) — сейчас работает только сигналами.")
            return
        if not self.has_creds:
            await self.tg.send("⚠️ Авто-торговля включена, но не заданы BINANCE_API_KEY и (BINANCE_PRIVATE_KEY или BINANCE_API_SECRET) — работает только сигналами.")
            return
        if not C.BINANCE_TESTNET and C.LIVE_CONFIRM != "YES":
            await self.tg.send("⚠️ Для РЕАЛЬНОЙ торговли нужно LIVE_CONFIRM=YES. Сейчас авто-торговля выключена, бот работает сигналами.")
            return
        warned = False
        while True:
            try:
                await self._sync_time()
                await self._load_info(force=True)
                eq, avail = await self._equity()
                await self._reconcile()
                break
            except Exception as e:
                log.exception("trader start xato")
                if not self.banned():
                    await self.tg.send(f"❌ Авто-торговля не запущена: {e}\nПроверьте ключ API и права (Enable Futures).")
                    return
                if not warned:
                    warned = True
                    await self.tg.send(f"⏳ {self.ban_text()}. Запросы к Binance остановлены, запущусь сам.")
                await asyncio.sleep(max(5, self.ban_until - time.time() + 5))
        await self.tg.send(f"💼 <b>Авто-торговля включена</b> · {self.mode()}\n"
                           f"Баланс: ${eq:.2f} (доступно ${avail:.2f})\n"
                           f"Риск на сделку {C.RISK_PCT:g}% · плечо авто (макс x{C.MAX_LEVERAGE}) · "
                           f"дневной лимит {C.DAILY_LOSS_PCT:g}% · пауза после {C.MAX_LOSS_STREAK} убытков подряд\n"
                           f"Команды: /trade · /pause · /resume · /closeall")
        while True:
            await asyncio.sleep(2)
            try:
                if self.banned():
                    continue
                if self.real:
                    await self._watch_once()
                elif time.time() - self.inf_ts > 6 * 3600:
                    await self._load_info(force=True)
            except Exception:
                log.exception("watch xato")
                await asyncio.sleep(3)

    # ------------------------------------------------------------------ Telegram buyruqlari
    async def status_text(self):
        L = [f"💼 <b>Авто-торговля</b> · {self.mode()}"]
        if not self.ready:
            L.append("Выключена (нужны TRADING_ENABLED=1, ключ API; для реала — LIVE_CONFIRM=YES)")
            return "\n".join(L)
        try:
            eq, avail = await self._equity()
            L.append(f"Баланс: ${eq:.2f} · доступно ${avail:.2f}")
        except Exception as e:
            L.append(f"❌ Баланс недоступен: {e}")
        L.append(f"Торгуются режимы: {', '.join(C.LIVE_MODES)} · профиль выхода {exits.live_name()}")
        L.append(f"За день: {self.st['day_pnl']:+.3f} USDT · убытков подряд: {self.st['streak']}")
        L.append("⛔ Пауза: " + self.st["why"] if self.st["paused"] else "✅ Торговля активна")
        if self.blocked:
            L.append("⚠️ " + self.blocked)
        r = self.real
        if r:
            L.append(f"Позиция: {'LONG' if r['d'] == 1 else 'SHORT'} {r['sym']} · {_s(r['qty'])} @ {r['entry']:g} · x{r['lev']} · стоп {r['sl_px']:g}")
        else:
            L.append("Открытых сделок нет")
        return "\n".join(L)

    async def command(self, cmd, args):
        if cmd == "/trade":
            return await self.status_text()
        if cmd == "/pause":
            self.st.update(paused=True, why="вручную")
            self._save()
            return "⛔ Новые входы остановлены. Открытая сделка продолжит вестись. Возобновить: /resume"
        if cmd == "/resume":
            if not self.ready:
                return "Авто-торговля выключена в настройках."
            self.st.update(paused=False, why="", streak=0)
            self._save()
            return "✅ Торговля возобновлена."
        if cmd == "/closeall":
            if not self.ready:
                return "Авто-торговля выключена."
            async with self.lock:
                n = 0
                for p in await self._positions():
                    amt = _dec(p["positionAmt"])
                    await self._cancel_all(p["symbol"])
                    await self._market_close(p["symbol"], abs(amt), "BUY" if amt > 0 else "SELL")
                    n += 1
                self.real, self.blocked = None, ""
                self.st.update(paused=True, why="вручную (closeall)")
                self._save()
            return f"🧹 Закрыто позиций: {n}. Ордера отменены. Торговля на паузе — продолжить: /resume"
        return "?"
