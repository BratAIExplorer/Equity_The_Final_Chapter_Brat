"""Tests for watchdog.decide(). Run:  python tests/test_watchdog.py"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import watchdog as w

ok = True


def check(name: str, cond: bool) -> None:
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


def at(day: int, h: int, m: int) -> datetime.datetime:
    return w.IST.localize(datetime.datetime(2026, 12, day, h, m))   # 16 Dec 2026 = Wednesday


now = at(16, 11, 0)
msg, marks = w.decide(now, at(16, 10, 55), {})
check("healthy: one daily OK message", msg and "OK" in msg)
check("healthy: no second OK the same day", w.decide(at(16, 11, 10), at(16, 11, 5), marks)[0] is None)
msg, marks2 = w.decide(now, at(16, 10, 30), marks)
check("30 min quiet: warns", msg and "NOT WORKING" in msg)
check("no repeat within the hour", w.decide(at(16, 11, 30), at(16, 10, 30), marks2)[0] is None)
check("repeats after an hour", w.decide(at(16, 12, 5), at(16, 10, 30), marks2)[0] is not None)
msg, marks3 = w.decide(at(16, 12, 10), at(16, 12, 8), marks2)
check("recovery is announced", msg and "again" in msg and not marks3["warned_at"])
check("never scanned: warns", "never" in w.decide(now, None, {})[0])
check("silent before 9:40", w.decide(at(16, 9, 20), None, {})[0] is None)
check("silent after close", w.decide(at(16, 16, 0), None, {})[0] is None)
check("silent on Saturday", w.decide(at(19, 11, 0), None, {})[0] is None)
check("silent on a holiday", w.decide(at(25, 11, 0), None, {})[0] is None)
print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
