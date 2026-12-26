"""
Offline tests for the trade diary and report.
Run from the project folder:  python tests/test_diary.py
"""
import datetime, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
os.chdir(tempfile.mkdtemp())
import trade_diary as d

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

now = datetime.datetime(2026, 12, 28, 10, 0)
check("empty diary reads as no rows", d.rows() == [])
d.record("SIGNAL", "AAA", 10, price=100.0, when=now)
d.record("BUY", "AAA", 10, price=101.0, result="done", when=now)
d.record("SELL", "AAA", 10, pnl=350.0, result="done", when=now)
d.record("SELL", "BBB", 5, pnl=-120.5, result="done", when=now)
d.record("SELL", "CCC", 5, result="done", when=now)                       # profit unknown
d.record("SELL", "DDD", 5, pnl=999.0, result="not_confirmed", when=now)   # must not count
d.record("SELL", "EEE", 5, result="refused", reason="no CDSL, try later", when=now)
d.record("SELL", "OLD", 1, pnl=50.0, result="done", when=now - datetime.timedelta(days=30))
rows = d.rows()
check("every line is kept, commas in a reason included", len(rows) == 8 and rows[6]["reason"] == "no CDSL, try later")

s = d.score(rows, since=now - datetime.timedelta(days=7))
check("week counts signals and buys", s["signals"] == 1 and s["buys"] == 1)
check("week counts sells that happened", s["sells"] == 3)
check("wins and losses", s["wins"] == 1 and s["losses"] == 1)
check("booked profit ignores unconfirmed and unknown", s["booked"] == 229.5)
check("refused and unconfirmed are counted apart", s["refused"] == 1 and s["not_confirmed"] == 1)
check("all time includes older trades", d.score(rows)["booked"] == 279.5)

text = d.score_text(rows, now)
check("score message shows week and all time", "229.50" in text and "279.50" in text)

page = d.report_html(rows, now, health=["Broker: logged in"],
                     holdings=[{"tradingsymbol": "UP", "quantity": 1, "pnl": 5.0},
                               {"tradingsymbol": "<DOWN>", "quantity": 2, "pnl": -900.0}])
check("report shows health, trades and worst holding first",
      "Broker: logged in" in page and "EEE" in page and page.index("&lt;DOWN&gt;") < page.index(">UP<"))
check("report escapes text", "<DOWN>" not in page)
check("report works with nothing in it", "No trades yet" in d.report_html([], now, health=[], holdings=None))

d.DIARY_FILE = os.getcwd()          # a folder: writing must fail quietly, never stop an order
d.record("BUY", "ZZZ", 1)
check("a diary write failure is swallowed", True)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
