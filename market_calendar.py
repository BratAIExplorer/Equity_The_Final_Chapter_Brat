"""
When is the NSE open? Weekends and official holidays are shut; the owner can override any single day.

Holiday dates: nseindia.com > Resources > Holidays (Equities), read on 26 Dec 2026.
ponytail: hand-typed list up to 2027. Add 2028 when NSE publishes it (the bot warns if the year is missing).

Telegram commands (saved in market_days.json):
    openday 2027-10-29 18:00 19:00   trade on a special day (no times = 9:15 to 15:30)
    closeday 2027-05-03              stay shut (a holiday announced late)
    resetday 2027-05-03              back to the official calendar
    days                             show your changes and the next holidays
"""
import datetime
import json
import os
from typing import Optional

DAYS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_days.json")
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)

HOLIDAYS = {datetime.date.fromisoformat(d) for d in (
    "2026-01-15 2026-01-26 2026-03-03 2026-03-26 2026-03-31 2026-04-03 2026-04-14 2026-05-01 "
    "2026-05-28 2026-06-26 2026-09-14 2026-10-02 2026-10-20 2026-11-10 2026-11-24 2026-12-25 "
    "2027-01-26 2027-03-10 2027-03-22 2027-03-26 2027-04-14 2027-04-15 2027-04-19 2027-05-17 "
    "2027-06-16 2027-10-29"
).split()}
YEARS = {d.year for d in HOLIDAYS}

USAGE = ("Use: `openday 2027-10-29 18:00 19:00` (times optional), `closeday 2027-05-03`, "
         "`resetday 2027-05-03`, or `days`.")


def load_days() -> dict:
    """{"YYYY-MM-DD": ["HH:MM", "HH:MM"] to open, or None to stay shut}. Damaged or missing file = no changes."""
    try:
        with open(DAYS_FILE, encoding="utf-8") as f:
            days = json.load(f)
        return days if isinstance(days, dict) else {}
    except (OSError, ValueError):
        return {}


def session(day: datetime.date) -> "Optional[tuple[datetime.time, datetime.time]]":
    """(open, close) for that day, or None if the market is shut."""
    days = load_days()
    key = day.isoformat()
    if key in days:
        if not days[key]:
            return None
        start, end = (datetime.time.fromisoformat(t) for t in days[key])
        return start, end
    if day.weekday() >= 5 or day in HOLIDAYS:
        return None
    return OPEN, CLOSE


def is_open(now: datetime.datetime) -> bool:
    hours = session(now.date())
    return bool(hours) and hours[0] <= now.time() <= hours[1]


def coverage_warning(today: datetime.date) -> Optional[str]:
    if today.year in YEARS:
        return None
    return (f"⚠️ I have no NSE holiday list for {today.year}, so I treat every weekday as open. "
            "Ask for the list to be added.")


def command(text: str, today: datetime.date) -> str:
    """Handles openday / closeday / resetday / days. Returns the reply to send."""
    parts = text.split()
    cmd = parts[0].lower()
    days = load_days()
    if cmd == "days" and len(parts) == 1:
        mine = [f"{d}: " + (f"OPEN {v[0]}-{v[1]}" if v else "CLOSED") for d, v in sorted(days.items())
                if d >= today.isoformat()]
        coming = sorted(d for d in HOLIDAYS if d >= today)[:5]
        lines = ["Your changes: " + ("; ".join(mine) or "none"),
                 "Next holidays: " + (", ".join(d.strftime("%d %b %Y") for d in coming) or "not listed")]
        return "\n".join(lines + [w for w in [coverage_warning(today)] if w])
    try:
        day = datetime.date.fromisoformat(parts[1])
        if day < today:
            return "That date is in the past. " + USAGE
        if cmd == "openday" and len(parts) in (2, 4):
            start, end = (datetime.time.fromisoformat(t) for t in parts[2:]) if len(parts) == 4 else (OPEN, CLOSE)
            if start >= end:
                return "The start time must be before the end time. " + USAGE
            value = [start.strftime("%H:%M"), end.strftime("%H:%M")]
            reply = f"✅ {day:%a %d %b %Y}: I will treat the market as OPEN {value[0]}-{value[1]} India time."
        elif cmd == "closeday" and len(parts) == 2:
            value, reply = None, f"✅ {day:%a %d %b %Y}: I will treat the market as CLOSED."
        elif cmd == "resetday" and len(parts) == 2:
            value, reply = None, f"✅ {day:%a %d %b %Y}: back to the official calendar."
        else:
            return USAGE
    except (ValueError, IndexError):
        return USAGE
    days = {d: v for d, v in days.items() if d != day.isoformat()}
    if cmd != "resetday":
        days[day.isoformat()] = value
    try:
        with open(DAYS_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(days, f, indent=2)
        os.replace(DAYS_FILE + ".tmp", DAYS_FILE)
    except OSError:
        return "❌ NOT saved (the server could not write the file). Nothing changed."
    return reply
