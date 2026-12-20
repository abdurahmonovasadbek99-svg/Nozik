import asyncio
import json
import logging

import aiohttp

import config as C

log = logging.getLogger("tg")

# Doimiy pastki menyu (eski bot tugmalarini almashtiradi)
KEYBOARD = {
    "keyboard": [
        [{"text": "📊 Статус"}, {"text": "📈 Статистика"}],
        [{"text": "📅 Отчёт"}, {"text": "⚙️ Настройки"}],
        [{"text": "💼 Торговля"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}
BUTTONS = {
    "📊 Статус": "status", "📈 Статистика": "stats", "📅 Отчёт": "report", "⚙️ Настройки": "settings", "💼 Торговля": "trade_status",
    # eski bot tugmalari - bosilsa menyu yangilanadi
    "🔍 Сканирование": "status", "📊 Отчёт": "report",
}
COMMANDS = {"/status": "status", "/stats": "stats", "/report": "report", "/settings": "settings"}


class Telegram:
    def __init__(self, session):
        self.session = session
        self.api = f"https://api.telegram.org/bot{C.BOT_TOKEN}"
        self.subs = []          # obunachilar (tracker holati bilan umumiy ro'yxat)
        self.offset = 0
        self.ctx = {}           # menyu tugmalari uchun matn beruvchi funksiyalar

    # ---------- qabul qiluvchilar ----------
    def recipients(self):
        out = []
        for c in C.CHAT_IDS + [str(x) for x in self.subs]:
            if c and c not in out:
                out.append(c)
        return out

    # ---------- yuborish ----------
    async def _send_one(self, chat, text, reply_to=None, markup=None):
        data = {"chat_id": chat, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True}
        if markup:
            data["reply_markup"] = markup
        if reply_to:
            data["reply_to_message_id"] = reply_to
            data["allow_sending_without_reply"] = True
        for _ in range(3):
            try:
                async with self.session.post(f"{self.api}/sendMessage", json=data,
                                             timeout=aiohttp.ClientTimeout(total=10)) as r:
                    j = await r.json()
                if j.get("ok"):
                    return j["result"]["message_id"]
                if j.get("error_code") == 429:
                    await asyncio.sleep(j.get("parameters", {}).get("retry_after", 2))
                    continue
                log.warning("Telegram xato (%s): %s", chat, j.get("description"))
                return None
            except Exception as e:
                log.warning("Telegram ulanish xatosi: %s", e)
                await asyncio.sleep(1)
        return None

    async def send(self, text, reply_to=None, to=None, markup=None):
        """Hammaga (yoki `to` ro'yxatiga) yuboradi. Qaytaradi: {chat_id: message_id}."""
        chats = to if to is not None else self.recipients()
        if not C.BOT_TOKEN or not chats:
            print("\n[TELEGRAM dry-run]\n" + text + "\n")
            return {}
        res = await asyncio.gather(*[self._send_one(c, text, (reply_to or {}).get(c), markup) for c in chats])
        return {c: m for c, m in zip(chats, res) if m}

    async def send_document(self, chat, name, data, caption=""):
        if not C.BOT_TOKEN:
            return
        form = aiohttp.FormData()
        form.add_field("chat_id", chat)
        form.add_field("caption", caption)
        form.add_field("document", data, filename=name, content_type="text/csv")
        try:
            async with self.session.post(f"{self.api}/sendDocument", data=form,
                                         timeout=aiohttp.ClientTimeout(total=30)) as r:
                j = await r.json()
            if not j.get("ok"):
                log.warning("sendDocument: %s", j.get("description"))
        except Exception as e:
            log.warning("sendDocument xato: %s", e)

    async def delete(self, chat, mid):
        if not C.BOT_TOKEN:
            return
        try:
            async with self.session.post(f"{self.api}/deleteMessage",
                                         json={"chat_id": chat, "message_id": mid},
                                         timeout=aiohttp.ClientTimeout(total=8)):
                pass
        except Exception:
            pass

    # ---------- buyruqlar (/start, /id, /stop, /add, /del, /subs) ----------
    async def poll(self, save):
        if not C.BOT_TOKEN:
            return
        while True:
            try:
                async with self.session.get(
                    f"{self.api}/getUpdates",
                    params={"offset": self.offset, "timeout": 25,
                            "allowed_updates": json.dumps(["message"])},
                    timeout=aiohttp.ClientTimeout(total=35),
                ) as r:
                    j = await r.json()
                if not j.get("ok"):
                    log.warning("getUpdates: %s", j.get("description"))
                    await asyncio.sleep(10)
                    continue
                for u in j["result"]:
                    self.offset = u["update_id"] + 1
                    msg = u.get("message")
                    if msg and msg.get("text"):
                        await self._handle(msg, save)
            except Exception as e:
                log.debug("poll xato: %s", e)
                await asyncio.sleep(3)

    async def _handle(self, msg, save):
        chat = str(msg["chat"]["id"])
        parts = msg["text"].strip().split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]
        admin = chat in C.CHAT_IDS
        who = msg.get("from", {})
        name = ("@" + who["username"]) if who.get("username") else who.get("first_name", "?")

        async def say(text, to=chat, kb=False):
            await self._send_one(to, text, markup=KEYBOARD if kb else None)

        allowed = admin or chat in self.subs
        action = BUTTONS.get(msg["text"].strip()) or COMMANDS.get(cmd)
        if action or cmd == "/menu":
            if not allowed:
                await say(f"🔒 Бот закрытый. Ваш ID: <code>{chat}</code>")
            elif action in ("settings", "trade_status") and not admin:
                await say("⚙️ Настройки доступны только администратору.", kb=True)
            elif action:
                res = self.ctx[action]()
                if asyncio.iscoroutine(res):
                    res = await res
                await say(res, kb=True)
            else:
                await say("Меню обновлено ✅", kb=True)
            return

        if cmd == "/id":
            await say(f"Ваш ID: <code>{chat}</code>")

        elif cmd == "/start":
            if admin or chat in self.subs:
                await say("✅ Вы подписаны на сигналы Pump/Dump.\n/stop — отписаться", kb=True)
            elif C.ACCESS_CODE and args and args[0] == C.ACCESS_CODE:
                self.subs.append(chat)
                save()
                await say("✅ Доступ открыт! Вы будете получать сигналы и отчёты.\n/stop — отписаться", kb=True)
                for a in C.CHAT_IDS:
                    await say(f"👤 Новый подписчик: {name} · <code>{chat}</code>", to=a)
            else:
                hint = "\nЕсли у вас есть код: <code>/start КОД</code>" if C.ACCESS_CODE else ""
                await say(f"🔒 Бот закрытый.\nВаш ID: <code>{chat}</code>\n"
                          f"Отправьте этот ID администратору для доступа.{hint}")
                for a in C.CHAT_IDS:
                    await say(f"🔔 Запрос доступа: {name}\nID: <code>{chat}</code>\n"
                              f"Разрешить: <code>/add {chat}</code>", to=a)

        elif cmd == "/stop":
            if chat in self.subs:
                self.subs.remove(chat)
                save()
                await say("Вы отписаны. Вернуться: /start")
            else:
                await say("Вы не в списке подписчиков.")

        elif cmd == "/add" and admin and args:
            uid = args[0]
            if uid.lstrip("-").isdigit() and uid not in self.recipients():
                self.subs.append(uid)
                save()
                await say(f"✅ Добавлен: <code>{uid}</code>")
                await say("✅ Вам открыт доступ к сигналам Pump/Dump.", to=uid, kb=True)
            else:
                await say("Укажите числовой ID: <code>/add 123456789</code> (или он уже в списке).")

        elif cmd == "/del" and admin and args:
            if args[0] in self.subs:
                self.subs.remove(args[0])
                save()
                await say(f"🗑 Удалён: <code>{args[0]}</code>")
            else:
                await say("Такого ID нет среди подписчиков.")

        elif cmd in ("/trade", "/pause", "/resume", "/closeall") and admin:
            await say(await self.ctx["trade"](cmd, args))

        elif cmd == "/oi" and admin:
            sym = args[0] if args else "BTCUSDT"
            await say(await self.ctx["oi"](sym))

        elif cmd == "/export" and admin:
            data = self.ctx["export"]()
            await self.send_document(chat, "trades.csv", data, "📤 Все сделки (CSV) — отправьте файл Claude на разбор")

        elif cmd == "/subs" and admin:
            txt = "👥 <b>Админы</b>: " + ", ".join(C.CHAT_IDS)
            txt += "\n<b>Подписчики</b>: " + (", ".join(self.subs) if self.subs else "нет")
            await say(txt)
