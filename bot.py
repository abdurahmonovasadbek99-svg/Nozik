import asyncio, contextvars, hashlib, hmac, io, json, logging, os, re, time
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from urllib.parse import urlencode
import aiohttp
from aiohttp import web
import strategy as st
import dump

E = os.environ.get
TOKEN = E("BOT_TOKEN")
OWNERS = [int(x) for x in E("OWNER_ID", "").replace(";", ",").split(",") if x.strip()]
TARGET = contextvars.ContextVar("target", default=None)   # buyruq bergan chat
LIVE = E("MODE", "PAPER").upper() == "LIVE"
KEY, SECRET = E("BINANCE_KEY", ""), E("BINANCE_SECRET", "")
BN = "https://testnet.binancefuture.com" if E("TESTNET") == "1" else "https://fapi.binance.com"
BB = "https://api.bybit.com"
RISK, MAXN, LEV = float(E("RISK_USDT", "0.2")), float(E("MAX_NOTIONAL", "25")), int(E("LEVERAGE", "3"))
MAX_OPEN, DAY_LOSS, MINVOL = int(E("MAX_OPEN", "1")), float(E("MAX_DAY_LOSS", "0.8")), float(E("MIN_VOLUME", "5000000"))
TZ = timezone(timedelta(hours=5))
S = {"open": [], "closed": [], "msgs": [], "paused": False, "daily": "", "weekly": "", "cool": {}, "pump_on": True, "dump_on": True}
ERR = deque(maxlen=100); STATS = {"scans": 0, "checked": 0, "skip_gap": 0, "skip_old": 0, "skip_size": 0, "signals": 0}
RULES, http, db = {}, None, None
lock = asyncio.Lock()
OFFSET = 0           # VPS soati bilan Binance soati farqi (ms)
BAN_UNTIL = 0.0      # Binance 429/418: до этого времени запросы не шлём

def err(where, e):
    logging.warning("%s: %r", where, e); ERR.append([int(time.time()), where, repr(e)[:300]])

# ---------- saqlash ----------
LAST = None      # oxirgi yozilgan holat: o'zgarmasa bazaga tegmaymiz (Neon uxlaydi)
DB_WARN = ""

async def load():
    global db, DB_WARN
    raw = None
    if E("DATABASE_URL"):
        try:
            import asyncpg
            db = await asyncpg.create_pool(E("DATABASE_URL"), min_size=0, max_size=2,
                                           max_inactive_connection_lifetime=60, statement_cache_size=0)
            await db.execute("create table if not exists kv(k text primary key, v text)")
            raw = await db.fetchval("select v from kv where k='tradebot'")
        except Exception as e:
            if LIVE: raise          # LIVE'da ochiq sdelkalar tarixisiz ishlash xavfli
            db = None; DB_WARN = "\n⚠️ База не работает: история пропадёт при рестарте."; err("db", e)
    if not db and os.path.exists("state.json"):
        raw = open("state.json").read()
    if raw: S.update(json.loads(raw))

async def save():
    global LAST
    raw = json.dumps(S)
    if raw == LAST: return
    try:
        if db:
            await db.execute("insert into kv values('tradebot',$1) on conflict(k) do update set v=$1", raw)
        else:
            with open("state.tmp", "w") as f: f.write(raw)
            os.replace("state.tmp", "state.json")
        LAST = raw
    except Exception as e:
        err("save", e)      # saqlash xatosi savdoni to'xtatmasin

# ---------- tarmoq ----------
BB_GAP = 0.2          # Bybit so'rovlari orasidagi eng kam vaqt (s)
bb_next = 0.0

async def get(url, **params):
    global bb_next
    bybit = url.startswith(BB)
    for attempt in range(4):
        if bybit:                      # barcha vazifalar uchun umumiy navbat
            slot = max(time.time(), bb_next); bb_next = slot + BB_GAP
            await asyncio.sleep(slot - time.time())
        async with http.get(url, params=params) as r:
            if r.status != 200: raise RuntimeError(f"{r.status} {url} {(await r.text())[:150]}")
            d = await r.json()
        if not (bybit and d.get("retCode") == 10006): return d
        bb_next = time.time() + 2 * (attempt + 1)      # limit: kutib qayta urinish
    return d

async def bn(method, path, signed=True, **p):
    global BAN_UNTIL
    if time.time() < BAN_UNTIL: raise RuntimeError("Binance: пауза из-за лимита")
    if signed:
        p.update(timestamp=int(time.time()*1000) + OFFSET, recvWindow=5000)
        q = urlencode(p)
        q += "&signature=" + hmac.new(SECRET.encode(), q.encode(), hashlib.sha256).hexdigest()
    else:
        q = urlencode(p)
    async with http.request(method, f"{BN}{path}?{q}", headers={"X-MBX-APIKEY": KEY} if signed else {}) as r:
        if r.status in (418, 429):
            body = await r.text(); m = re.search(r"banned until (\d{13})", body)
            wait = int(r.headers.get("Retry-After") or (600 if r.status == 418 else 60))
            BAN_UNTIL = int(m.group(1))/1000 if m else time.time() + wait
            until = datetime.fromtimestamp(BAN_UNTIL, TZ).strftime("%d.%m %H:%M")
            await send(f"⏳ Лимит Binance до {until}. Проверьте открытые позиции и стопы вручную.")
            raise RuntimeError(f"Binance {r.status}")
        d = await r.json()
        if r.status != 200: raise RuntimeError(f"Binance {path}: {d}")
        return d

async def sync_time():
    global OFFSET
    t0 = time.time()
    server = (await bn("GET", "/fapi/v1/time", False))["serverTime"]
    OFFSET = int(server - (t0 + time.time()) / 2 * 1000)

async def price(sym):
    return float((await bn("GET", "/fapi/v1/ticker/price", False, symbol=sym))["price"])

async def klines(sym, tf, n=250):
    d = await get(BB + "/v5/market/kline", category="linear", symbol=sym, interval=tf, limit=n)
    if d["retCode"] != 0: raise RuntimeError(d["retMsg"])
    return [[float(x) for x in k] for k in d["result"]["list"][:0:-1]]   # faqat yopilgan shamlar

async def tickers():
    d = await get(BB + "/v5/market/tickers", category="linear")
    if d["retCode"] != 0: raise RuntimeError(d["retMsg"])
    return {t["symbol"]: t for t in d["result"]["list"] if t["symbol"].endswith("USDT")}

async def rules():
    info = await bn("GET", "/fapi/v1/exchangeInfo", False)
    for s in info["symbols"]:
        if s["status"] != "TRADING" or s["contractType"] != "PERPETUAL": continue
        f = {x["filterType"]: x for x in s["filters"]}
        lot = f.get("MARKET_LOT_SIZE", f["LOT_SIZE"])
        RULES[s["symbol"]] = {"step": lot["stepSize"], "min": float(lot["minQty"]),
                              "tick": f["PRICE_FILTER"]["tickSize"], "notional": float(f["MIN_NOTIONAL"]["notional"])}

def rnd(x, step, mode=ROUND_DOWN):
    s = Decimal(step)
    return format((Decimal(str(x)) / s).to_integral_value(mode) * s, "f")

# ---------- telegram ----------
async def tg(method, data=None, form=None):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    async with http.post(url, json=data if form is None else None, data=form,
                         timeout=aiohttp.ClientTimeout(total=70)) as r:
        d = await r.json()
    if not d.get("ok"): raise RuntimeError(f"TG {method}: {d.get('description')}")
    return d["result"]

def remember(chat, mid):
    S["msgs"].append([chat, mid, time.time()])

async def send(text, reply=None, kb=None):
    """Buyruqqa faqat so'ragan odamga, signallar ikkalasiga. {chat: message_id} qaytaradi."""
    sent = {}
    for chat in ([TARGET.get()] if TARGET.get() else OWNERS):
        data = {"chat_id": chat, "text": text, "parse_mode": "HTML"}
        rid = (reply or {}).get(str(chat))
        if rid: data["reply_parameters"] = {"message_id": rid, "allow_sending_without_reply": True}
        if kb: data["reply_markup"] = {"inline_keyboard": kb}
        try:
            m = await tg("sendMessage", data); remember(chat, m["message_id"]); sent[str(chat)] = m["message_id"]
        except Exception as e:
            err("send", e)
    return sent

MENU = [[{"text": "📊 Статус", "callback_data": "status"}, {"text": "💼 Открытые сделки", "callback_data": "open"}],
        [{"text": "🔥 Топ движения", "callback_data": "top"}, {"text": "📅 За день", "callback_data": "day"}],
        [{"text": "🗓 За неделю", "callback_data": "week"}, {"text": "🧾 Файл диагностики", "callback_data": "diag"}],
        [{"text": "🟢 Pump вкл/выкл", "callback_data": "pump"}, {"text": "🔴 Dump вкл/выкл", "callback_data": "dump"}],
        [{"text": "⏸ Пауза / ▶️ Продолжить", "callback_data": "pause"}]]

# ---------- birjalar ----------
async def exchanges(sym):
    base = sym[:-4]
    async def bybit():
        t = (await tickers())[sym]; return float(t["turnover24h"]), float(t["price24hPcnt"])*100
    async def binance():
        t = await bn("GET", "/fapi/v1/ticker/24hr", False, symbol=sym); return float(t["quoteVolume"]), float(t["priceChangePercent"])
    async def gate():
        t = (await get("https://api.gateio.ws/api/v4/futures/usdt/tickers", contract=base+"_USDT"))[0]
        return float(t["volume_24h_quote"]), float(t["change_percentage"])
    async def okx():
        t = (await get("https://www.okx.com/api/v5/market/ticker", instId=base+"-USDT-SWAP"))["data"][0]
        last, o = float(t["last"]), float(t["open24h"])
        return float(t["volCcy24h"])*last, (last/o-1)*100
    res = await asyncio.gather(bybit(), binance(), gate(), okx(), return_exceptions=True)
    total = sum(r[0] for r in res if not isinstance(r, Exception)) or 1
    out = ["<b>Объём за 24 часа</b>"]
    for n, r in zip(("Bybit", "Binance", "Gate", "OKX"), res):
        out.append(f"{n}: —" if isinstance(r, Exception) else
                   f"{n}: {r[0]/1e6:.1f}M ({r[0]/total*100:.0f}%) | {r[1]:+.2f}%")
    return "\n".join(out)

async def frames(sym):
    out = ["<b>Рост и объём (Bybit)</b>"]
    for name, tf in (("1m","1"), ("5m","5"), ("15m","15"), ("1h","60"), ("4h","240")):
        k = (await klines(sym, tf, 2))[-1]
        out.append(f"{name}: {(k[4]/k[1]-1)*100:+.2f}% | {k[6]/1e6:.2f}M")
    return "\n".join(out)

# ---------- savdo ----------
def today():
    return datetime.now(TZ).strftime("%Y-%m-%d")

def day_pnl():
    return sum(t["pnl"] for t in S["closed"] if datetime.fromtimestamp(t["exit_ts"], TZ).strftime("%Y-%m-%d") == today())

async def place_stop(t, stop):
    r = RULES[t["sym"]]
    o = await bn("POST", "/fapi/v1/algoOrder", algoType="CONDITIONAL", symbol=t["sym"],
                 side="SELL" if t["side"] == "LONG" else "BUY", type="STOP_MARKET",
                 triggerPrice=rnd(stop, r["tick"], ROUND_HALF_UP), quantity=t["qty"],
                 reduceOnly="true", workingType="CONTRACT_PRICE")
    return o["algoId"]

async def market_close(t):
    await bn("POST", "/fapi/v1/order", symbol=t["sym"], side="SELL" if t["side"] == "LONG" else "BUY",
             type="MARKET", quantity=t["qty"], reduceOnly="true")

async def open_trade(sym, sig, signal_price):
    r = RULES[sym]
    fresh = float((await tickers())[sym]["lastPrice"]); p = await price(sym)
    if abs(fresh / signal_price - 1) * 100 > 0.3:      # signal eskirgan
        STATS["skip_old"] += 1; return False
    gap = (p / fresh - 1) * 100                         # ikki birja farqi
    if abs(gap) > 0.3:
        STATS["skip_gap"] += 1; return False
    notional = min(RISK / ((sig["stop_pct"] + 0.12) / 100), MAXN)
    qty = rnd(notional / p, r["step"])
    if float(qty) < r["min"] or float(qty)*p < r["notional"]:
        STATS["skip_size"] += 1; return False
    d = 1 if sig["side"] == "LONG" else -1
    if LIVE:
        try: await bn("POST", "/fapi/v1/marginType", symbol=sym, marginType="ISOLATED")
        except Exception as e:
            if "-4046" not in str(e): raise          # -4046: уже isolated
        await bn("POST", "/fapi/v1/leverage", symbol=sym, leverage=LEV)
        o = await bn("POST", "/fapi/v1/order", symbol=sym, side="BUY" if d > 0 else "SELL",
                     type="MARKET", quantity=qty, newOrderRespType="RESULT")
        p = float(o["avgPrice"]) or p
    t = {**sig, "sym": sym, "qty": qty, "entry": p, "stop": p*(1-d*sig["stop_pct"]/100), "peak": 0.0,
         "low": 0.0, "lock": None, "ts": time.time(), "gap": round(gap, 3), "algo": None, "live": LIVE, "moves": []}
    if LIVE:
        try:
            t["algo"] = await place_stop(t, t["stop"])
        except Exception as e:
            err("stop", e)
            try:
                await market_close(t); await send(f"⚠️ {sym}: стоп не установлен, позиция закрыта.")
            except Exception as e2:
                err("close", e2); S["paused"] = True; await save()
                await send(f"🚨 {sym}: позиция БЕЗ СТОПА! Закройте её вручную в Binance.")
            return False
    S["open"].append(t); await save()
    text = (f"{'🟢' if d>0 else '🔴'} <b>{sig['side']} #{sym}</b> {'LIVE' if LIVE else 'PAPER'}\n"
            f"Вход: <code>{p:g}</code>\nСтоп: <code>{t['stop']:g}</code> (-{sig['stop_pct']}%)\n"
            f"Размер: {float(qty)*p:.2f} USDT\n"
            f"Тренд 1h: {sig['trend1h_age']} свечей | 4h: {sig['trend4h_age']} свечей{' ⚠️ слабеет' if sig['weak4h'] else ''}\n"
            f"Импульс {sig['impulse']}% | откат {sig['depth']*100:.0f}%")
    try:
        text += "\n\n" + await frames(sym) + "\n\n" + await exchanges(sym)
    except Exception as e:
        err("info", e)
    t["msg"] = await send(text); await save()
    return True

async def finish(t, exit_price, pnl=None):
    d = 1 if t["side"] == "LONG" else -1
    pct = d*(exit_price/t["entry"]-1)*100 - 0.1
    if pnl is None: pnl = pct/100*float(t["qty"])*t["entry"]
    t.update(exit=exit_price, exit_ts=time.time(), pct=round(pct, 3), pnl=round(pnl, 4))
    S["open"].remove(t); S["closed"] = (S["closed"] + [t])[-2000:]
    S["cool"][t["sym"]] = time.time() + 3600; await save()
    await send(f"{'✅' if pnl>0 else '❌'} <b>{t['sym']} закрыта</b> (стоп)\n"
               f"Результат: {pct:+.2f}% | {pnl:+.3f} USDT\nМаксимум: +{t['peak']:.2f}%", reply=t.get("msg"))

async def manage(t):
    d = 1 if t["side"] == "LONG" else -1
    p = await price(t["sym"])
    move = d*(p/t["entry"]-1)*100
    t["peak"], t["low"] = max(t["peak"], move), min(t["low"], move)
    if t["live"]:
        pos = await bn("GET", "/fapi/v3/positionRisk", symbol=t["sym"])
        if not any(float(x["positionAmt"]) != 0 for x in pos):
            tr = await bn("GET", "/fapi/v1/userTrades", symbol=t["sym"], startTime=int(t["ts"]*1000)-5000)
            side = "SELL" if d > 0 else "BUY"
            ex = [x for x in tr if x["side"] == side]
            q = sum(float(x["qty"]) for x in ex)
            xp = sum(float(x["price"])*float(x["qty"]) for x in ex)/q if q else p
            net = sum(float(x["realizedPnl"]) - (float(x["commission"]) if x["commissionAsset"] == "USDT" else 0) for x in tr)
            await bn("DELETE", "/fapi/v1/algoOpenOrders", symbol=t["sym"])
            return await finish(t, xp, net if q else None)
    elif d*(p - t["stop"]) <= 0:
        return await finish(t, p)
    lk = st.lock_pct(t["peak"])
    if lk is None or (t["lock"] is not None and lk <= t["lock"]): return
    new = t["entry"]*(1+d*lk/100)
    if t["live"]:
        if d*(p-new) <= 0:                       # narx allaqachon stopdan o'tgan
            await market_close(t); return
        old = t["algo"]
        t["algo"] = await place_stop(t, new)     # avval yangisi, keyin eskisi
        try: await bn("DELETE", "/fapi/v1/algoOrder", algoId=old)
        except Exception as e: err("cancel", e)
    t["stop"], t["lock"] = new, lk
    t["moves"].append([int(time.time()), lk]); await save()
    await send(f"🔒 <b>{t['sym']}</b> стоп перенесён: <code>{new:g}</code> (+{lk}% зафиксировано)\nПик: +{t['peak']:.2f}%", reply=t.get("msg"))

async def scan():
    if S["paused"] or len(S["open"]) >= MAX_OPEN or day_pnl() <= -DAY_LOSS: return
    tk = await tickers()
    pool = [s for s, t in tk.items() if s in RULES and float(t["turnover24h"]) >= MINVOL
            and S["cool"].get(s, 0) < time.time() and all(o["sym"] != s for o in S["open"])]
    pool.sort(key=lambda s: float(tk[s]["price24hPcnt"]))
    jobs = []
    if S["pump_on"]: jobs += [(s, "LONG") for s in pool[-30:]]
    if S["dump_on"]: jobs += [(s, "SHORT") for s in pool[:30]]
    btc15 = await klines("BTCUSDT", "15", 10)
    found = []
    for s, side in jobs:
        try:
            k60 = await klines(s, "60", 400)
            if st.trend(k60)[0] != (1 if side == "LONG" else -1): continue
            k240 = await klines(s, "240", 400)
            if len(k240) < 210: continue
            k1, k5, k15 = await klines(s, "1", 60), await klines(s, "5", 100), await klines(s, "15", 100)
            if side == "LONG":
                sig = st.setup(k1, k5, k15, k60, k240, "LONG")
            else:
                sig = dump.setup(k1, k5, k15, k60, k240, float(tk[s].get("fundingRate") or 0), btc15)
            if sig: found.append((sig["score"], s, sig, k1[-1][4]))
            STATS["checked"] += 1
        except Exception as e:
            err("scan "+s, e)
        await asyncio.sleep(0.25)
    STATS["scans"] += 1; STATS["signals"] += len(found)
    for _, s, sig, bp in sorted(found, key=lambda x: x[0], reverse=True):
        async with lock:
            if await open_trade(s, sig, bp): break

# ---------- hisobot ----------
def report(days, title):
    start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days-1)
    ts = [t for t in S["closed"] if t["exit_ts"] >= start.timestamp()]
    if not ts: return f"<b>{title}</b>\nЗакрытых сделок нет."
    win = [t["pnl"] for t in ts if t["pnl"] > 0]; loss = [t["pnl"] for t in ts if t["pnl"] <= 0]
    out = [f"📈 <b>{title}</b>", f"Сделок: {len(ts)} | прибыльных: {len(win)} ({len(win)/len(ts)*100:.0f}%)",
           f"Результат: {sum(win)+sum(loss):+.3f} USDT",
           f"Profit factor: {sum(win)/abs(sum(loss)):.2f}" if sum(loss) else "Profit factor: —"]
    for side in ("LONG", "SHORT"):
        x = [t for t in ts if t["side"] == side]
        if x: out.append(f"{side}: {len(x)} шт, {sum(t['pnl'] for t in x):+.3f}")
    early = [t for t in ts if t["pnl"] <= 0 and t["peak"] < 0.3]
    out.append(f"Сразу пошли против (ошибка входа): {len(early)}")
    return "\n".join(out)

async def diagnostics():
    data = {"generated": datetime.now(TZ).isoformat(), "mode": "LIVE" if LIVE else "PAPER",
            "settings": {"risk": RISK, "max_notional": MAXN, "leverage": LEV, "max_open": MAX_OPEN, "min_volume": MINVOL},
            "stats": STATS, "open": S["open"], "closed": S["closed"][-500:], "errors": list(ERR)}
    raw = json.dumps(data, indent=1).encode()
    for chat in ([TARGET.get()] if TARGET.get() else OWNERS):
        f = aiohttp.FormData()
        f.add_field("chat_id", str(chat))
        f.add_field("document", io.BytesIO(raw), filename=f"diagnostika_{today()}.json")
        f.add_field("caption", "Отправьте этот файл Claude.")
        try:
            m = await tg("sendDocument", form=f); remember(chat, m["message_id"])
        except Exception as e:
            err("diag", e)

async def command(c):
    async with lock:
        if c == "status":
            await send(f"📊 <b>Статус</b>\n{'LIVE' if LIVE else 'PAPER'} | {'⏸ пауза' if S['paused'] else '▶️ работает'}\n"
                       f"Pump {'✅' if S['pump_on'] else '⛔️'} | Dump {'✅' if S['dump_on'] else '⛔️'}\nСканов: {STATS['scans']} | открыто: {len(S['open'])}\nСегодня: {day_pnl():+.3f} USDT (лимит -{DAY_LOSS})\nОшибок: {len(ERR)}\nСигналов: {STATS['signals']} | пропуск: старый {STATS['skip_old']}, разница {STATS['skip_gap']}, размер {STATS['skip_size']}", kb=MENU)
        elif c == "open":
            await send("\n\n".join(f"<b>{t['side']} {t['sym']}</b>\nВход {t['entry']:g} | стоп {t['stop']:g}\nПик +{t['peak']:.2f}%"
                                   for t in S["open"]) or "Открытых сделок нет.", kb=MENU)
        elif c == "top":
            tk = await tickers()
            top = sorted((t for t in tk.values() if float(t["turnover24h"]) >= MINVOL),
                         key=lambda t: float(t["price24hPcnt"]), reverse=True)
            await send("🔥 <b>Движение за 24 часа</b>\n" + "\n".join(
                f"{t['symbol']}: {float(t['price24hPcnt'])*100:+.1f}% | {float(t['turnover24h'])/1e6:.0f}M"
                for t in top[:7] + top[-7:]) + "\n\nПодробнее: /coin BTC", kb=MENU)
        elif c.startswith("coin "):
            s = c[5:].upper().removesuffix("USDT") + "USDT"
            await send(f"<b>{s[:20]}</b>\n" + await frames(s) + "\n\n" + await exchanges(s), kb=MENU)
        elif c == "day": await send(report(1, "Дневной отчёт"), kb=MENU)
        elif c == "week": await send(report(7, "Недельный отчёт"), kb=MENU)
        elif c == "diag": await diagnostics()
        elif c in ("pump", "dump"):
            S[c+"_on"] = not S[c+"_on"]
            await send(f"{c.upper()} модуль: {'✅ включён' if S[c+'_on'] else '⛔️ выключен'}", kb=MENU)
        elif c == "pause":
            S["paused"] = not S["paused"]
            await send("⏸ Новые сделки остановлены (открытые отслеживаются)." if S["paused"] else "▶️ Работа продолжается.", kb=MENU)
        else:
            await send("🤖 <b>Главное меню</b>\nCoin: /coin BTC", kb=MENU)
        await save()

async def updates():
    off = 0
    while True:
        try:
            for u in await tg("getUpdates", {"offset": off, "timeout": 50}):
                off = u["update_id"] + 1
                cb, m = u.get("callback_query"), u.get("message")
                uid = (cb or m or {}).get("from", {}).get("id")
                if uid not in OWNERS: continue
                TARGET.set(uid)
                try:
                    if cb:
                        await tg("answerCallbackQuery", {"callback_query_id": cb["id"]}); await command(cb["data"])
                    else:
                        remember(uid, m["message_id"]); await command(m.get("text", "").lstrip("/"))
                except Exception as e:
                    err("cmd", e); await send("⚠️ Команда не выполнена.")
        except Exception as e:
            err("updates", e); await asyncio.sleep(5)

async def watcher():
    while True:
        for t in list(S["open"]):
            try:
                async with lock: await manage(t)
            except Exception as e:
                err("manage "+t["sym"], e)
        await asyncio.sleep(3)

async def scanner():
    while True:
        try:
            if not RULES: await rules()
            await scan()
        except Exception as e:
            err("scanner", e)
        await asyncio.sleep(45)

async def clock():
    while True:
        try:
            if LIVE: await sync_time()
            now = datetime.now(TZ)
            if now.hour >= 22 and S["daily"] != today():
                if await send(report(1, "Дневной отчёт")):
                    S["daily"] = today()
                    if now.weekday() == 6: await send(report(7, "Недельный отчёт"))
                    await diagnostics(); await save()
            keep = {(int(c), m) for t in S["open"] for c, m in (t.get("msg") or {}).items()}
            for item in list(S["msgs"]):
                age = time.time() - item[2]
                # Telegram 48 soatdan eski xabarni o'chirtirmaydi
                if age > 47*3600 or (age > 24*3600 and (item[0], item[1]) not in keep):
                    try: await tg("deleteMessage", {"chat_id": item[0], "message_id": item[1]})
                    except Exception as e: err("delete", e)
                    S["msgs"].remove(item)
            await save()
        except Exception as e:
            err("clock", e)
        await asyncio.sleep(60)

async def preflight():
    """Проверки перед реальной торговлей."""
    if (await bn("GET", "/fapi/v1/positionSide/dual"))["dualSidePosition"]:
        raise SystemExit("Включите One-way режим в Binance Futures")
    known = {t["sym"] for t in S["open"]}
    alien = [p["symbol"] for p in await bn("GET", "/fapi/v3/positionRisk")
             if float(p["positionAmt"]) != 0 and p["symbol"] not in known]
    if alien:
        S["paused"] = True
        await send(f"🚨 Есть позиции не от бота: {', '.join(alien)}. Проверьте стопы. Бот на паузе.")

async def main():
    global http
    if not TOKEN or not OWNERS: raise SystemExit("Нужны BOT_TOKEN и OWNER_ID")
    if LIVE and not (KEY and SECRET): raise SystemExit("Для LIVE нужны ключи Binance")
    http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    await load()
    if LIVE:
        await sync_time(); await preflight()
    app = web.Application(); app.router.add_get("/", lambda r: web.Response(text="ok"))
    run = web.AppRunner(app); await run.setup()
    await web.TCPSite(run, "0.0.0.0", int(E("PORT", "8080"))).start()
    await send(f"🤖 Бот запущен ({'LIVE' if LIVE else 'PAPER'}){DB_WARN}", kb=MENU)
    await asyncio.gather(updates(), watcher(), scanner(), clock())

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main())
