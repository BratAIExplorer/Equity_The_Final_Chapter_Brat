"""
Watchman for the bot. Run it every 10 minutes from OUTSIDE the bot (Task Scheduler or cron).

The bot touches heartbeat.txt after every scan that got real data (about every 6 minutes in market hours).
If that file goes quiet, the bot has crashed, frozen or cannot fetch data -> Telegram warning.
Once a day it also sends an "OK" message, so silence itself is a warning sign
(the whole machine may be off).

    python watchdog.py          normal check
    python watchdog.py --test   send a test message now
"""
import datetime
import json
import os
import sys

import pytz
import requests
from dotenv import load_dotenv

import market_calendar

HERE = os.path.dirname(os.path.abspath(__file__))
IST = pytz.timezone("Asia/Kolkata")
HEARTBEAT = os.path.join(HERE, "heartbeat.txt")
MARKS = os.path.join(HERE, "watchdog_state.json")
STALE_MINUTES = 20
REPEAT_WARNING_MINUTES = 60


def decide(now: datetime.datetime, last_beat: "datetime.datetime | None", marks: dict) -> "tuple[str | None, dict]":
    """Return (message to send or None, new marks). Pure function, so it can be tested."""
    hours = market_calendar.session(now.date())     # holidays and special days: see market_calendar.py
    if not hours:
        return None, marks
    check_from = (datetime.datetime.combine(now.date(), hours[0]) + datetime.timedelta(minutes=25)).time()
    if not check_from <= now.time() <= hours[1]:
        return None, marks
    age = None if last_beat is None else (now - last_beat).total_seconds() / 60
    if age is None or age > STALE_MINUTES:
        warned = marks.get("warned_at")
        if warned and (now - datetime.datetime.fromisoformat(warned)).total_seconds() < REPEAT_WARNING_MINUTES * 60:
            return None, marks
        seen = "never" if age is None else f"{age:.0f} minutes ago"
        return (f"🔴 BOT NOT WORKING. Last successful scan: {seen}. "
                "Check the computer/server and restart the bot.", {**marks, "warned_at": now.isoformat()})
    today = now.date().isoformat()
    if marks.get("warned_at"):
        return "🟢 Bot is scanning again.", {**marks, "warned_at": None, "ok_date": today}
    if marks.get("ok_date") != today:
        return f"🟢 Bot health OK. Last scan {age:.0f} min ago.", {**marks, "ok_date": today}
    return None, marks


def tag_title(text: str) -> str:
    """_Brat at the end of the first line (plain text, no escaping needed)."""
    head, sep, rest = text.partition("\n")
    return f"{head}_Brat{sep}{rest}"


def send(text: str) -> bool:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_ADMIN_ID")
    if not token or not chat:
        print("watchdog: Telegram settings missing in .env")
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": tag_title(text)}, timeout=10)
        return r.status_code == 200
    except requests.RequestException as e:
        print(f"watchdog: send failed ({type(e).__name__})")   # never print the URL: it holds the token
        return False


def main() -> int:
    load_dotenv(os.path.join(HERE, ".env"))
    if "--test" in sys.argv:
        ok = send("🧪 Watchman test: if you can read this, bot-failure warnings will reach you.")
        print("sent" if ok else "FAILED")
        return 0 if ok else 1
    now = datetime.datetime.now(IST)
    beat = None
    if os.path.exists(HEARTBEAT):
        beat = datetime.datetime.fromtimestamp(os.path.getmtime(HEARTBEAT), IST)
    try:
        with open(MARKS, encoding="utf-8") as f:
            marks = json.load(f)
    except (OSError, ValueError):
        marks = {}
    message, new_marks = decide(now, beat, marks)
    if message and send(message):          # only remember it if it really went out
        with open(MARKS, "w", encoding="utf-8") as f:
            json.dump(new_marks, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
