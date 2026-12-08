"""Minimal Telegram Bot API client. The API base address is a setting (TELEGRAM_API_BASE), so the same code
talks to the course simulator (http://127.0.0.1:8082) or to https://api.telegram.org.
The bot token is part of the URL; it is never logged or put in an error message."""
from __future__ import annotations

from datetime import datetime

import requests


class TelegramError(Exception):
    def __init__(self, msg: str, maybe_sent: bool = False):
        super().__init__(msg)
        self.maybe_sent = maybe_sent  # True when the request may have reached Telegram (read timeout)


class Telegram:
    def __init__(self, api_base: str, token: str, timeout: float = 35.0):
        if not token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")
        self._url = f"{api_base.rstrip('/')}/bot{token}/"
        self.timeout = timeout

    def _call(self, method: str, **params) -> object:
        try:
            r = requests.post(self._url + method, json=params, timeout=self.timeout)
            body = r.json()
        except (requests.ConnectionError, requests.ConnectTimeout) as e:  # never reached Telegram
            raise TelegramError(f"{method}: {type(e).__name__}") from None  # no URL: it holds the token
        except (requests.RequestException, ValueError) as e:              # may have been delivered
            raise TelegramError(f"{method}: {type(e).__name__}", maybe_sent=True) from None
        if not body.get("ok"):
            raise TelegramError(f"{method}: {body.get('description', 'not ok')}")
        return body["result"]

    def get_me(self) -> dict:
        return self._call("getMe")

    def get_updates(self, offset: int, wait: int = 20) -> list[dict]:
        """Text messages as {update_id, chat_id, message_id, date, text}; other updates come back with text=""
        so their offset still moves (and they get a ticket marked for a person)."""
        out = []
        for u in self._call("getUpdates", offset=offset, timeout=wait, allowed_updates=["message"]):
            m = u.get("message") or u.get("edited_message") or {}
            out.append({"update_id": u["update_id"], "chat_id": (m.get("chat") or {}).get("id", ""),
                        "message_id": m.get("message_id"),
                        "date": datetime.fromtimestamp(m["date"]).isoformat() if m.get("date") else None, "text": m.get("text") or ""})
        return out

    def send_message(self, chat_id: str, text: str) -> int:
        res = self._call("sendMessage", chat_id=chat_id, text=text)
        return int(res.get("message_id", 0)) if isinstance(res, dict) else 0
