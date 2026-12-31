"""
Offline tests for the company health colours. Pretend Yahoo tables, no internet.
Run from the project folder:  python tests/test_fundamentals.py
"""
import os, sys, tempfile, datetime, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
os.chdir(tempfile.mkdtemp())
import pandas as pd
import fundamentals as f

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

NOW, OLD = pd.Timestamp("2026-03-31"), pd.Timestamp("2025-03-31")
TODAY = datetime.date(2026, 12, 31)
def tables(**change):
    rows = {"TotalRevenue": (120, 100), "NetIncome": (24, 20), "EBIT": (50, 40), "InterestExpense": (5, 5),
            "StockholdersEquity": (100, 90), "TotalDebt": (20, 20)}
    rows.update(change)
    t = pd.DataFrame(rows, index=[NOW, OLD], dtype=float).T
    return t.loc[["TotalRevenue", "NetIncome", "EBIT", "InterestExpense"]], t.loc[["StockholdersEquity", "TotalDebt"]]
def colours(lender=False, **change):
    overall, checks = f.judge(f.work_out(*tables(**change), today=TODAY), lender)
    return overall, "".join(c for c, _ in checks)

check("healthy company: all green", colours() == ("🟢", "🟢🟢🟢🟢🟢"))
# Real CLEANMAX figures from Screener, Rs. crore; EBIT = 1.6 x interest
check("CLEANMAX: growing but heavy debt = red", colours(TotalRevenue=(1913, 1496), NetIncome=(86, 19), EBIT=(1258, 1000),
      InterestExpense=(786, 663), StockholdersEquity=(4639, 2563), TotalDebt=(12684, 8087)) == ("🔴", "🟢🟢🔴🔴🔴"))
check("one red is never green", colours(InterestExpense=(40, 5))[0] == "🟠")
check("made a loss = red profit", colours(NetIncome=(-5, 20))[1][1] == "🔴")
check("loss to profit = amber, no silly percent", colours(NetIncome=(24, -20))[1][1] == "🟠")
check("negative equity = red, never green", colours(StockholdersEquity=(-10, 5))[1][2] == "🔴")
check("missing debt is grey, not green", colours(TotalDebt=(None, None)) == ("🟢", "🟢🟢🟢⚪🟢"))
check("fewer than 3 known = grey", colours(TotalDebt=(None, None), EBIT=(None, None), StockholdersEquity=(None, None))[0] == "⚪")
check("bank: debt and interest skipped", colours(lender=True, TotalDebt=(9000, 1)) == ("🟢", "🟢🟢🟢"))
check("accounts older than 18 months: nothing shown", f.work_out(*tables(), today=datetime.date(2028, 1, 1)) is None)
check("empty Yahoo reply: nothing shown", f.work_out(pd.DataFrame(), pd.DataFrame(), today=TODAY) is None)
check("no year before: growth is grey", f.judge(f.work_out(*[t[[NOW]] for t in tables()], today=TODAY), False)[1][0][0] == "⚪")

renamed = [x.rename(index={"TotalRevenue": "OperatingRevenue"}) for x in tables()]
check("Yahoo calls sales OperatingRevenue", f.work_out(*renamed, today=TODAY) == f.work_out(*tables(), today=TODAY) is not None)

check("no numbers: grey n/a and still a link", "⚪ n/a" in f.block("M&M", None) and "/company/M%26M/" in f.block("M&M", None))
check("broken numbers: grey, no crash", "⚪ n/a" in f.block("TCS", {"oops": 1}))

# --- background fetch
good = f.work_out(*tables(), today=TODAY)
def wait_idle():
    end = time.time() + 5
    while f._busy and time.time() < end: time.sleep(0.01)
def slow(symbol): time.sleep(0.5); return good
f.fetch = slow
start = time.time(); f.prefetch("TCS"); took = time.time() - start
check("prefetch returns at once", took < 0.2 and f.cached("TCS") is None)
wait_idle()
check("then the numbers are saved", f.cached("TCS") == good)
calls = []
f.fetch = lambda s: calls.append(s) or good
f.prefetch("TCS"); wait_idle()
check("fresh numbers are not fetched again", not calls)
f.CACHE_SECONDS = -1
check("old numbers are not used", f.cached("TCS") is None)
f.CACHE_SECONDS = 7 * 86400
def down(s): raise ConnectionError("Yahoo is down")
f.fetch = down
f.prefetch("INFY"); wait_idle()
check("Yahoo down: nothing saved, can try again", f.cached("INFY") is None and not f._busy)
open(f.CACHE_FILE, "w").write("{broken")
check("broken cache file: no crash", f.cached("TCS") is None)

open(f.CACHE_FILE, "w").write('{"TCS": {"at": "x", "numbers": 1}, "INFY": 5}')
check("damaged cache entries: no crash", f.cached("TCS") is None and f.cached("INFY") is None)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
