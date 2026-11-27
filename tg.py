"""Telegram delivery for jetwatch: a message with one "Track it live" button.
Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID; without them alerts are printed instead."""
import json
import os
import urllib.request


def send_link(text: str, label: str, url: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not (token and chat):
        print(f"{text}\n{label}: {url}\n", flush=True)
        return True
    body = json.dumps({"chat_id": chat, "text": text,
                       "reply_markup": {"inline_keyboard": [[{"text": label, "url": url}]]}}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", body,
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except OSError:
        return False
