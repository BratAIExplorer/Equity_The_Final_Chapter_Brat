"""Tests for market_calendar. Run:  python tests/test_calendar.py"""
import datetime
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import market_calendar as mc

mc.DAYS_FILE = os.path.join(tempfile.mkdtemp(), "market_days.json")
ok = True


def check(name: str, cond: bool) -> None:
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


def at(y: int, mo: int, d: int, h: int, m: int) -> datetime.datetime:
    return datetime.datetime(y, mo, d, h, m)


check("normal weekday open", mc.is_open(at(2026, 12, 24, 11, 0)))
check("before 9:15 closed", not mc.is_open(at(2026, 12, 24, 9, 14)))
check("after 15:30 closed", not mc.is_open(at(2026, 12, 24, 15, 31)))
check("Saturday closed", not mc.is_open(at(2026, 12, 26, 11, 0)))
check("Christmas 2026 (Friday) closed", not mc.is_open(at(2026, 12, 25, 11, 0)))
check("Republic Day 2027 closed", not mc.is_open(at(2027, 1, 26, 11, 0)))

sunday, today = datetime.date(2027, 2, 7), datetime.date(2027, 1, 2)
reply = mc.command("openday 2027-02-07 18:00 19:00", today)
check("openday is confirmed", "OPEN" in reply and "18:00" in reply)
check("special Sunday open inside its hours", mc.is_open(at(2027, 2, 7, 18, 30)))
check("special Sunday shut outside its hours", not mc.is_open(at(2027, 2, 7, 11, 0)))
mc.command("openday 2027-01-26", today)
check("openday without times = normal hours, even on a holiday", mc.is_open(at(2027, 1, 26, 11, 0)))
mc.command("closeday 2027-01-04", today)
check("closeday shuts a normal weekday", not mc.is_open(at(2027, 1, 4, 11, 0)))
mc.command("resetday 2027-01-04", today)
check("resetday goes back to normal", mc.is_open(at(2027, 1, 4, 11, 0)))
check("days lists the changes", "2027-02-07" in mc.command("days", today))

for bad in ("openday", "openday tomorrow", "openday 2027-13-01", "openday 2027-02-07 19:00 18:00",
            "openday 2027-02-07 18:00", "openday 2026-01-01", "closeday 2027-01-05 10:00 11:00"):
    check(f"rejected: {bad}", "OPEN" not in mc.command(bad, today) and "CLOSED" not in mc.command(bad, today))
check("bad commands saved nothing new", sorted(mc.load_days()) == ["2027-01-26", "2027-02-07"])

with open(mc.DAYS_FILE, "w") as f:
    f.write("{broken")
check("a damaged file falls back to the official calendar", not mc.is_open(at(2027, 1, 26, 11, 0)))
check("no warning while the list covers the year", mc.coverage_warning(datetime.date(2027, 6, 1)) is None)
check("warns when the year has no holiday list", "2028" in mc.coverage_warning(datetime.date(2028, 1, 3)))
print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
