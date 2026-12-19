import asyncio
import logging

import aiohttp

import config as C

log = logging.getLogger("tg")


class Telegram:
    def __init__(self, session):
        self.session = session
        self.api = f"https://api.telegram.org/bot{C.BOT_TOKEN}"

    async def send(self, text, reply_to=None):
        if not C.BOT_TOKEN or not C.CHAT_ID:
            print("\n[TELEGRAM dry-run]\n" + text + "\n")
            return None
        data = {"chat_id": C.CHAT_ID, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True}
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
                log.warning("Telegram xato: %s", j)
                return None
            except Exception as e:
                log.warning("Telegram ulanish xatosi: %s", e)
                await asyncio.sleep(1)
        return None

    async def delete(self, mid):
        if not C.BOT_TOKEN:
            return
        try:
            async with self.session.post(f"{self.api}/deleteMessage",
                                         json={"chat_id": C.CHAT_ID, "message_id": mid},
                                         timeout=aiohttp.ClientTimeout(total=8)):
                pass
        except Exception:
            pass
