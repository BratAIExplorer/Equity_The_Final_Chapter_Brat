"""
Offline end-to-end tests: fake broker, fake Telegram. No real orders, no real messages.
Run from the project folder:  python tests/test_bot.py
"""
import os, sys, json, tempfile, datetime
os.environ["TELEGRAM_BOT_TOKEN"] = "dummy"
os.environ["TELEGRAM_ADMIN_ID"] = "1"
for k in ("ZERODHA_API_KEY", "ZERODHA_API_SECRET", "ZERODHA_CLIENT_ID"):
    os.environ[k] = "dummy"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
os.chdir(tempfile.mkdtemp())          # state/log/excel files go to a throwaway folder
import numpy as np, pandas as pd
import macd_excel_bot as b
_real_etf_symbols = b.etf_symbols if hasattr(b, 'etf_symbols') else None
b.etf_symbols = lambda: set()
b.NAMES_LIST_URL = "http://127.0.0.1:9/"     # tests never go online for the company list

msgs = []
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text)
ok = True
def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

# --- 1. sell_due
check("default sells at exactly 10% gain", b.sell_due(None, 100, 110, 10))        # paid 1000
check("default holds just under 10%", not b.sell_due(None, 99.9, 109.99, 10))
check("default holds Rs.300 that is only 1.2%", not b.sell_due(None, 300, 253, 100))  # paid 25000
check("default holds when price missing", not b.sell_due(None, 0, 0, 10))
check("default holds when cost cannot be known", not b.sell_due(None, 500, 10, 10))
check("profit rule 800 holds at 500", not b.sell_due({"type": "profit", "value": 800}, 500, 0, 1))
check("profit rule 800 sells at 800", b.sell_due({"type": "profit", "value": 800}, 800, 0, 1))
check("price rule sells at/above price", b.sell_due({"type": "price", "value": 100}, 10, 100, 1))
check("price rule holds below price", not b.sell_due({"type": "price", "value": 100}, 5000, 99.9, 1))
check("price rule holds when last price missing", not b.sell_due({"type": "price", "value": 100}, 5000, 0, 1))

# --- 2. Telegram commands
b.handle_sell_command("setsell TCS 800")
b.handle_sell_command("setsell INFY @1500")
b.handle_sell_command("setsell BAD abc")
b.handle_sell_command("sells")
rules = b.load_state()["custom_sell"]
check("setsell profit saved", rules["TCS"] == {"type": "profit", "value": 800.0})
check("setsell price saved", rules["INFY"] == {"type": "price", "value": 1500.0})
check("bad number rejected", "BAD" not in rules)
check("sells lists rules", "TCS" in msgs[-1] and "INFY" in msgs[-1])
b.handle_sell_command("clearsell INFY")
check("clearsell removes", "INFY" not in b.load_state()["custom_sell"])

# --- 3. auto-sell with a fake broker (no real orders)
class FakeKite:
    def holdings(self):
        return [
            {"tradingsymbol": "AAA", "quantity": 10, "pnl": 350.0, "last_price": 135},  # default: paid 1000, up 35% -> sell
            {"tradingsymbol": "TCS", "quantity": 5, "pnl": 500.0, "last_price": 4000},   # custom 800 -> hold
            {"tradingsymbol": "BBB", "quantity": 100, "pnl": 500.0, "last_price": 105},   # over Rs.300 but only 5% -> hold
        ]
    def positions(self):
        return {"net": [{"tradingsymbol": "CCC", "quantity": 3, "unrealised": 30.0, "last_price": 110}]}
class FakeClient:
    logged_in = True
    name = "FakeBroker"
    def __init__(self): self.kite = FakeKite(); self.orders = []
    def holdings(self): return self.kite.holdings()
    def positions(self): return self.kite.positions()
    def place_order(self, sym, ex, qty, action):
        self.orders.append((sym, qty, action)); return True, "ok"
fc = FakeClient(); b.broker_client = fc
b.check_and_autosell_holdings()
sold = {o[0] for o in fc.orders}
check("default stock sold at 35% gain", "AAA" in sold)
check("custom stock NOT sold at 500 (rule 800)", "TCS" not in sold)
check("5% gain (Rs.500) not sold", "BBB" not in sold)
check("position sold at 10% gain", "CCC" in sold)
fc.kite.holdings = lambda: [{"tradingsymbol": "TCS", "quantity": 5, "pnl": 850.0, "last_price": 4100}]
fc.kite.positions = lambda: {"net": []}
b.check_and_autosell_holdings()
check("custom stock sold at 850 (rule 800)", ("TCS", 5, "SELL") in fc.orders)
check("rule cleared after sell", "TCS" not in b.load_state().get("custom_sell", {}))

# --- 4. recency: only day 0 / day 1 post
rng = np.random.default_rng(7)
b.SIGNALS_FROM_DATE = "2000-01-01"
today = datetime.datetime.now(b.IST).date()
while today.weekday() >= 5: today -= datetime.timedelta(days=1)
found = {}
for seed in range(400):
    r = np.random.default_rng(seed)
    vals = 100 * np.exp(np.cumsum(r.normal(0.002, 0.012, 420)))
    s = pd.Series(vals)
    macd = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    up = (macd > sig).tolist(); m = macd.tolist(); g = sig.tolist()
    for i in range(300, 420):
        if not up[i]: continue
        j = i
        while j > 0 and up[j - 1]: j -= 1     # j = first bullish bar
        k = i - j
        if k <= 3 and k not in found:
            idx = pd.bdate_range(end=pd.Timestamp(today), periods=i + 1)
            ser = pd.Series(vals[:i + 1], index=idx)
            res = b.analyze_stock("TEST", ser, float(vals[i]), "daily")
            tail = ser.ewm(span=50, adjust=False).mean().iloc[-1] > ser.ewm(span=200, adjust=False).mean().iloc[-1] and vals[i] > ser.ewm(span=200, adjust=False).mean().iloc[-1]
            if tail:
                found[k] = res
    if len(found) == 4: break
print("days-since samples found:", sorted(found))
for k in sorted(found):
    res = found[k]
    if k <= 1:
        check(f"cross {k} day(s) ago is posted", res and res["action"] == "active" and res["data"]["Days Since Crossover"] == k)
    else:
        check(f"cross {k} days ago is NOT posted", res is None)

# --- 4b. launch-date gate: launch = last trading day, so yesterday's cross is hidden
def again(k):
    for seed in range(400):
        vals = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.002, 0.012, 420)))
        s = pd.Series(vals)
        macd = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
        up = (macd > macd.ewm(span=9, adjust=False).mean()).tolist()
        for i in range(300, 420):
            j = i
            while j > 0 and up[j] and up[j - 1]: j -= 1
            if not up[i] or i - j != k: continue
            ser = pd.Series(vals[:i + 1], index=pd.bdate_range(end=pd.Timestamp(today), periods=i + 1))
            e50 = ser.ewm(span=50, adjust=False).mean().iloc[-1]; e200 = ser.ewm(span=200, adjust=False).mean().iloc[-1]
            if e50 > e200 and vals[i] > e200:
                return ser, float(vals[i])
b.SIGNALS_FROM_DATE = today.strftime("%Y-%m-%d")
s0, p0 = again(0); s1, p1 = again(1)
r0 = b.analyze_stock("TEST", s0, p0, "daily"); r1 = b.analyze_stock("TEST", s1, p1, "daily")
check("on launch day, today's cross is posted", r0 and r0["action"] == "active")
check("on launch day, yesterday's cross is NOT posted", r1 is None)

# --- 5. weekly off
check("weekly scan flag is off", b.ENABLE_WEEKLY_SCAN is False)
# --- 6. Telegram buttons and typed replies, through the real handlers
posts = []
class _R:
    status_code = 200
    def json(self): return {"ok": True}
b.requests.post = lambda url, json=None, **kw: posts.append((url.rsplit("/", 1)[-1], json)) or _R()
b.fetch_live_ltp = lambda s: (s, 600.0)
fc = FakeClient(); fc.kite.holdings = lambda: []; fc.kite.positions = lambda: {"net": []}; b.broker_client = fc
def press(data, chat=1):
    posts.clear()
    b.handle_callback_query({"id": "q", "data": data, "message": {"chat": {"id": chat}, "message_id": 5, "text": "alert"}})
def typed(text, chat=1):
    b.handle_text_message({"chat": {"id": chat}, "text": text})
def buttons():
    mk = [j for n, j in posts if n == "editMessageReplyMarkup"][-1]["reply_markup"]["inline_keyboard"]
    return [x["callback_data"] for row in mk for x in row]

press("qty_half:KPIT:46:570.00:640.00:505.00");   check("50% button halves quantity", buttons()[0].startswith("buy:KPIT:23:"))
press("qty_double:KPIT:46:570.00:640.00:505.00"); check("Double button doubles quantity", buttons()[0].startswith("buy:KPIT:92:"))
press("qty_custom:KPIT:570.00:640.00:505.00"); typed("abc")
check("bad custom quantity rejected", "Invalid quantity" in msgs[-1])
posts.clear(); typed("15")
check("custom quantity applied to buttons", buttons()[0].startswith("buy:KPIT:15:"))
press("buy:KPIT:15:570.00:640.00:505.00")
check("Buy button places a BUY order for 15", fc.orders[-1] == ("KPIT", 15, "BUY"))
pos = b.load_state()["tracked_positions"]["KPIT"]
check("buy recorded at live price, not alert price", pos["buy_price"] == 600.0)
n = len(fc.orders); press("buy:KPIT:15", chat=999)
check("stranger's button press is ignored", len(fc.orders) == n)
typed("setsell KPIT 900", chat=999)
check("stranger's command is ignored", "KPIT" not in b.load_state().get("custom_sell", {}))
typed("setsell KPIT 900"); typed("sells")
check("typed setsell works through chat", b.load_state()["custom_sell"]["KPIT"]["value"] == 900.0)

# target / stop-loss alerts only notify, never sell
n = len(fc.orders); st = b.load_state()
b.check_tracked_positions(st, {"KPIT": 500.0})
check("stop-loss sends alert only, no order", "Stop Loss Hit" in msgs[-1] and len(fc.orders) == n)
b.check_tracked_positions(st, {"KPIT": 575.0})
check("target 1 sends alert only, no order", "Target 1 Met" in msgs[-1] and len(fc.orders) == n)

press("sell:KPIT:15")
check("Sell button places a SELL order", fc.orders[-1] == ("KPIT", 15, "SELL"))
check("position and custom rule cleared after sell",
      "KPIT" not in b.load_state()["tracked_positions"] and "KPIT" not in b.load_state().get("custom_sell", {}))
b.send_daily_summary(b.load_state())
check("daily summary lists the buy and the sell", "Daily Summary" in msgs[-1] and msgs[-1].count("KPIT") >= 2)

b.tap_block_until.clear()
fc.place_order = lambda *a: (False, "rejected by broker")
press("buy:KPIT:1")
check("broker rejection is reported", "Order Failed" in msgs[-1])
fc.logged_in = False
press("buy:KPIT:1")
check("no order when not logged in", "not logged in" in msgs[-1])

# --- 6b. bottom menu buttons are read-only
fc.logged_in = True; fc.place_order = lambda *a: fc.orders.append(a) or (True, "ok")
n_orders = len(fc.orders)
summary_before = b.load_state().get("last_summary_date")
st = b.load_state(); st["waiting_for_custom_qty"] = {"symbol": "KPIT", "message_id": 5, "t1": 1, "t2": 2, "sl": 0.5}; b.save_state(st)
typed(b.MENU_STATUS)
check("Status button shows status", "Bot Status" in msgs[-1] and "logged in" in msgs[-1])
check("menu tap is not read as a custom quantity", "waiting_for_custom_qty" in b.load_state())
st = b.load_state(); del st["waiting_for_custom_qty"]; b.save_state(st)
_send = b.send_telegram_message
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True   # a real send succeeds
typed(b.MENU_SUMMARY)
b.send_telegram_message = _send
check("Summary button sends summary", "Daily Summary" in msgs[-1])
check("on-demand summary does not cancel the 3:45 PM one", b.load_state().get("last_summary_date") == summary_before)
typed(b.MENU_RULES)
check("Sell Rules button lists rules", "sell" in msgs[-1].lower())
typed("/start")
check("/start shows the menu", "Menu" in msgs[-1])
typed(b.MENU_STATUS, chat=999); m = len(msgs)
check("menu buttons place no orders", len(fc.orders) == n_orders)
check("menu keyboard has no order words",
      not any(w in json.dumps(b.MENU_KEYBOARD).lower() for w in ("buy", "sell 1", "order")))

# --- 7. every message carries the _Brat tag on its title line
check("tag goes on the title line", b.tag_title("*Title*\nbody") == "*Title*\\_Brat\nbody")
check("tag on one-line message", b.tag_title("Cancelled.") == "Cancelled.\\_Brat")
import watchdog
check("watchman tag", watchdog.tag_title("OK") == "OK_Brat")

# --- 8. safety fixes from the code review
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
import logging
rec = logging.LogRecord("x", 40, "f", 1, "url https://api.telegram.org/bot123456:ABC_def-9/x failed", (), None)
b.RedactToken().filter(rec)
check("bot token is blanked in logs", "ABC_def" not in rec.msg and "bot<redacted>" in rec.msg)

def client(holdings=(), net=()):
    c = FakeClient(); c.kite.holdings = lambda: list(holdings); c.kite.positions = lambda: {"net": list(net)}
    b.broker_client = c; return c
row = {"tradingsymbol": "DUP", "quantity": 5, "pnl": 400.0, "last_price": 200}
c = client([row]); b.check_and_autosell_holdings(); b.check_and_autosell_holdings()
check("an accepted auto-sell is not sent twice", len(c.orders) == 1)
c = client([dict(row, tradingsymbol="REJ")]); tries = []
c.place_order = lambda *a: tries.append(a) or (False, "no CDSL authorisation")
b.check_and_autosell_holdings(); b.check_and_autosell_holdings()
check("a rejected auto-sell is not retried every 10s", len(tries) == 1)
pos = {"tradingsymbol": "INTRA", "quantity": 5, "unrealised": 900.0, "last_price": 1000}
c = client(net=[dict(pos, product="MIS", exchange="NSE"), dict(pos, tradingsymbol="FNO", product="NRML", exchange="NFO")])
b.check_and_autosell_holdings()
check("intraday and F&O positions are left alone", c.orders == [])

# a command typed while a scan is running must survive the scan's save
if os.path.exists(b.HEARTBEAT_FILE): os.remove(b.HEARTBEAT_FILE)
b.broker_client = None
series = pd.Series([1.0, 2.0])
b.get_nifty500_symbols = lambda: ["AAA"]
b.fetch_all_live_prices = lambda s: {"AAA": 10.0}
b.download_historical_data = lambda s: {"AAA": series}
b.update_excel_sheets = lambda *a: None
def fake_analyze(sym, ser, ltp, timeframe="daily"):
    b.handle_sell_command("setsell MIDSCAN 900")
    return {"action": "active", "data": {"Symbol": "AAA", "Timeframe": "Daily", "CMP": 10.0, "MACD Gap": 0.001,
        "Crossover Date": "2026-12-16", "Days Since Crossover": 0, "Quantity": 1, "Invested Amount": 10.0,
        "First Target Price": 11.0, "First Target EMA": "e", "Profit T1": 1.0, "Final Target Price": 12.0,
        "Final Target EMA": "e", "Profit Final": 2.0, "Stop Loss Price": 9.0, "Stop Loss EMA": "e", "Risk Amount": 1.0}}
b.analyze_stock = fake_analyze
asked = []
b.fundamentals.prefetch = asked.append       # tests never go online for company numbers
b.send_telegram_message = lambda text, reply_markup=None: False          # Telegram is failing
b.run_scan_cycle(b.load_state())
st = b.load_state()
check("sell rule typed mid-scan is not erased", "MIDSCAN" in st.get("custom_sell", {}))
check("a failed alert will be sent again", "AAA" not in st["alerted_crossovers"]["Daily"])
check("good scan writes the heartbeat", os.path.exists(b.HEARTBEAT_FILE))
sent = []
b.send_telegram_message = lambda text, reply_markup=None: sent.append((text, reply_markup)) or True
b.run_scan_cycle(b.load_state())
sent = [m for m in sent if "Bullish Signal" in m[0]]
check("alert: weak cross is amber, not green", "🟠 Crossed over, weak" in sent[0][0] and "🟢" not in sent[0][0])
check("alert goes out with grey n/a when company numbers are not ready", "*Fundamentals*: ⚪ n/a" in sent[0][0])
check("company numbers are asked for in the background", asked == ["AAA", "AAA"])
check("Buy and Sell buttons unchanged", [k["callback_data"] for k in sent[0][1]["inline_keyboard"][0]]
      == ["buy:AAA:1:11.00:12.00:9.00", "sell:AAA:1"])
b.send_telegram_message = lambda text, reply_markup=None: False
os.remove(b.HEARTBEAT_FILE)
b.download_historical_data = lambda s: {}
b.run_scan_cycle(b.load_state())
check("scan with no data writes NO heartbeat", not os.path.exists(b.HEARTBEAT_FILE))

from zerodha_client import ZerodhaClient, TokenException
z = ZerodhaClient("k", "s", "c")
class K:
    access_token = "t"
    def __init__(self, e): self.e = e
    def margins(self): raise self.e
z.kite = K(ConnectionError("blip")); z.logged_in = True
check("network blip keeps the Zerodha login", z.validate_session() is True)
z.kite = K(TokenException("expired"))
check("expired token logs out", z.validate_session() is False)

# --- 9. the order book decides what the user is told (mStock), and repeat taps are ignored
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
b.ORDER_CHECK_WAIT = 0

def booked(status, filled=0, price=0.0, why="", qty=10):
    """A fake broker that accepts every order as ID 77 and then reports the given order-book row."""
    c = client()
    def place(sym, ex, q, action):
        c.sent.append((sym, q, action)); return True, "Success: Order ID 77"
    c.sent = []
    c.place_order = place
    c.orders = lambda: [{"order_id": "77", "status": status, "filled": filled, "quantity": qty,
                       "average_price": price, "message": why}]
    return c

def today_trades():
    day = datetime.datetime.now(b.IST).strftime('%Y-%m-%d')
    return b.load_state().get("daily_trades", {}).get(day, {"buys": [], "sells": []})

def fresh():
    b.tap_block_until.clear(); b.sell_retry_after.clear(); b.save_state({}); msgs.clear()

fresh(); c = booked("Complete", 10, 601.5)
press("buy:FIL:10:1.00:2.00:0.50")
check("filled buy says BOUGHT with the fill price", "BOUGHT 10" in msgs[-1] and "601.5" in msgs[-1])
check("filled buy recorded at the fill price", b.load_state()["tracked_positions"]["FIL"]["buy_price"] == 601.5)
press("buy:FIL:10:1.00:2.00:0.50")
check("second tap is ignored", len(c.sent) == 1 and "Ignored" in msgs[-1])

fresh(); c = booked("Rejected", why="FUND LIMIT INSUFFICIENT")
press("buy:REJ:10")
check("rejected buy is reported with the reason", "Order Failed" in msgs[-1] and "FUND LIMIT" in msgs[-1])
check("rejected buy is not logged or tracked",
      today_trades()["buys"] == [] and "REJ" not in b.load_state().get("tracked_positions", {}))
press("buy:REJ:10")
check("a rejected order can be tried again at once", len(c.sent) == 2)

fresh(); c = booked("Pending")
press("buy:PEN:10")
check("pending buy says NOT CONFIRMED", "NOT CONFIRMED" in msgs[-1])
check("pending buy is marked unconfirmed in the log", today_trades()["buys"][0]["unconfirmed"])

fresh(); c = booked("x"); c.orders = lambda: (_ for _ in ()).throw(RuntimeError("down"))
press("sell:ERR:10")
check("unreadable order book means NOT CONFIRMED", "NOT CONFIRMED" in msgs[-1])
check("auto-sell will not add a second order after an unconfirmed manual sell", b.autosell_blocked("ERR"))

fresh(); c = booked("Cancelled", filled=4, price=50.0)
press("buy:PART:10")
check("part fill reports only what was bought", "BOUGHT 4" in msgs[-1] and today_trades()["buys"][0]["qty"] == 4)

fresh(); c = client(); c.place_order = lambda *a: c.orders.append(a) or (False, "UNCERTAIN: timeout")
press("buy:UNC:1"); press("buy:UNC:1")
check("tap after an uncertain order is ignored", len(c.orders) == 1 and "Ignored" in msgs[-1])

fresh(); b.handle_sell_command("setsell AUT 100"); msgs.clear()
c = booked("Rejected", why="no CDSL authorisation"); c.kite.holdings = lambda: [dict(row, tradingsymbol="AUT")]
b.check_and_autosell_holdings()
check("rejected auto-sell is reported as failed", "Auto-Sell NOT done" in msgs[-1] and "CDSL" in msgs[-1])
check("rejected auto-sell books no profit and keeps the custom rule",
      today_trades()["sells"] == [] and "AUT" in b.load_state().get("custom_sell", {}))

fresh(); c = booked("Pending"); c.kite.holdings = lambda: [dict(row, tradingsymbol="AUP")]
b.check_and_autosell_holdings()
check("pending auto-sell does not claim a booked profit",
      "NOT CONFIRMED" in msgs[-1] and b.load_state().get("cumulative_pnl", 0.0) == 0.0)
b.send_daily_summary(b.load_state())
check("daily report marks it unconfirmed and books nothing", "not confirmed" in msgs[-1] and "Total Realized P&L: " not in msgs[-1].replace("Cumulative", ""))

fresh(); c = booked("Complete", 5, 12.0, qty=5); c.kite.holdings = lambda: [dict(row, tradingsymbol="AUF")]
b.check_and_autosell_holdings()
check("filled auto-sell books the profit", "Profit Booked" in msgs[-1] and b.load_state()["cumulative_pnl"] == 400.0)

# --- 10. gaps found in review
fresh(); b.handle_sell_command("setsell KEEP @4200"); c = booked("Pending"); press("sell:KEEP:10")
check("a pending sell keeps the custom rule", "KEEP" in b.load_state()["custom_sell"])

fresh(); c = booked("Pending"); press("buy:RTY:10"); b.tap_block_until.clear()
c = booked("Complete", 10, 5.0); press("buy:RTY:10")
check("a confirmed retry replaces the unconfirmed log line",
      len(today_trades()["buys"]) == 1 and not today_trades()["buys"][0].get("unconfirmed"))

fresh(); c = booked("Pending"); c.kite.holdings = lambda: [dict(row, tradingsymbol="APT")]
b.check_and_autosell_holdings(); n = len(c.sent); press("sell:APT:5")
check("Sell tap is ignored while an auto-sell is pending", len(c.sent) == n and "Ignored" in msgs[-1])

fresh(); b.save_state({"tracked_positions": {"HALF": {"qty": 10, "buy_price": 40.0}}})
c = booked("Cancelled", filled=4, price=50.0); press("sell:HALF:10")
check("part fill says how many were NOT done", "4 of 10" in msgs[-1])
check("part sell keeps watching the rest", b.load_state()["tracked_positions"]["HALF"]["qty"] == 6)

fresh(); c = booked("Cancelled", filled=2, price=12.0, qty=5); c.kite.holdings = lambda: [dict(row, tradingsymbol="APF")]
b.check_and_autosell_holdings()
check("part auto-sell says how many were NOT sold", "2 of 5" in msgs[-1])

# --- 11. two order-book rejections and auto-sell gives up for the day
fresh(); b.sell_rejects.clear(); c = booked("Rejected", why="no CDSL authorisation"); c.kite.holdings = lambda: [dict(row, tradingsymbol="TWO")]
b.check_and_autosell_holdings(); b.sell_retry_after.clear(); b.check_and_autosell_holdings()
check("second order-book rejection says it is giving up", "giving up for today" in msgs[-1])
b.sell_retry_after.clear(); b.check_and_autosell_holdings()
check("no third try after two order-book rejections", len(c.sent) == 2)

# --- 12. trade diary, score and report
import trade_diary
def diary(): 
    return [(r["event"], r["symbol"], r["price"], r["pnl"], r["result"]) for r in trade_diary.rows()]
def reset_diary():
    fresh(); b.sell_rejects.clear()
    if os.path.exists(trade_diary.DIARY_FILE): os.remove(trade_diary.DIARY_FILE)

reset_diary(); booked("Complete", 10, 601.5); press("buy:DIA:10")
check("a filled buy is written in the diary", diary() == [("BUY", "DIA", "601.5", "", "done")])
press("sell:DIA:10")
check("a tracked sell records its profit", diary()[-1] == ("SELL", "DIA", "", "0.0", "done"))
reset_diary(); booked("Complete", 10, 50.0); press("sell:NEW:10")
check("profit is left blank when the buy price is unknown", diary() == [("SELL", "NEW", "", "", "done")])
reset_diary(); booked("Rejected", why="FUND LIMIT"); press("buy:NOP:10")
check("a refused order is written with its reason",
      diary() == [("BUY", "NOP", "", "", "refused")] and "FUND LIMIT" in trade_diary.rows()[0]["reason"])
reset_diary(); c = client(); c.place_order = lambda *a: (False, "UNCERTAIN: timeout"); press("buy:UNK:1")
check("an unclear order is written as unclear", diary() == [("BUY", "UNK", "", "", "unclear")])

posts.clear()
docs = []
b.requests.post = lambda url, json=None, **kw: docs.append((url.rsplit("/", 1)[-1], kw)) or _R()
c = client([row]); typed("score"); b.report_thread.join(5)
check("score command sends the score", "Weekly Score" in msgs[-1])
sent_doc = [kw for n, kw in docs if n == "sendDocument"]
page = sent_doc[0]["files"]["document"][1].decode("utf-8") if sent_doc else ""
check("score command also sends the report file", "Bot report" in page and "DUP" in page and "Broker" not in msgs[-1])
check("score and report place no orders", c.orders == [])
c = client([{"tradingsymbol": "GONE", "quantity": 5, "pnl": 400.0, "last_price": 200},
            {"tradingsymbol": "KEPT", "quantity": 4, "pnl": -20.0, "last_price": 10}],
           net=[{"tradingsymbol": "GONE", "quantity": -5, "product": "CNC", "exchange": "NSE"},
                {"tradingsymbol": "TODAY", "quantity": 2, "unrealised": 7.0, "last_price": 10}])
docs.clear(); typed("score"); b.report_thread.join(5)
page = [kw for n, kw in docs if n == "sendDocument"][0]["files"]["document"][1].decode("utf-8")
check("report leaves out shares already sold today", "GONE" not in page)
check("report includes shares bought today", "TODAY" in page and "Rs.-13.00" in page)
held = []
c.holdings = lambda: held.append(b.STATE_LOCK._is_owned()) or []
typed("score"); b.report_thread.join(5)
check("report is built without holding the trading lock", held == [False])
docs.clear(); typed(b.MENU_REPORT); b.report_thread.join(5)
check("Report button works too", len([1 for n, _ in docs if n == "sendDocument"]) == 1)
friday = datetime.datetime(2027, 1, 1, 16, 0); b.save_state({}); msgs.clear()
b.send_weekly_score_if_due(friday - datetime.timedelta(days=1))
check("no weekly score on Thursday", msgs == [])
b.send_weekly_score_if_due(friday); b.send_weekly_score_if_due(friday + datetime.timedelta(minutes=5))
check("weekly score goes once on Friday after 3:45", sum("Weekly Score" in m for m in msgs) == 1)

# --- 13. hold: auto-sell never touches these
fresh(); b.sell_rejects.clear()
held_row = dict(row, tradingsymbol="KEEPME")
c = client([held_row, dict(row, tradingsymbol="SELLME")],
           net=[{"tradingsymbol": "POSKEEP", "quantity": 3, "unrealised": 900.0, "last_price": 1000}])
typed("hold keepme POSKEEP-EQ")
check("hold saves the names, tidied", b.load_state()["held"] == ["KEEPME", "POSKEEP"])
check("hold says which names are not in the account", "not found" not in msgs[-1])
b.check_and_autosell_holdings()
check("held stocks are not auto-sold, others are", [o[0] for o in c.orders] == ["SELLME"])
typed("setsell KEEPME 100")
check("a sell rule on a held stock warns that hold wins", "on hold" in msgs[-1])
b.check_and_autosell_holdings()
check("hold beats a sell rule", [o[0] for o in c.orders] == ["SELLME"])
press("sell:KEEPME:5")
check("your own Sell button still works on a held stock", c.orders[-1][0] == "KEEPME")
check("a sell does not remove the hold", "KEEPME" in b.load_state()["held"])
typed("hold TYPOO")
check("a name not in the account is flagged", "not found" in msgs[-1] and "TYPOO" in msgs[-1])
typed("holds")
check("holds lists them", "KEEPME" in msgs[-1] and "POSKEEP" in msgs[-1])
typed("sells")
check("sell rules list shows the holds too", "On hold" in msgs[-1])
typed("unhold KEEPME TYPOO")
check("unhold removes and warns it can sell at once", b.load_state()["held"] == ["POSKEEP"] and "right away" in msgs[-1])
typed("hold", chat=999); typed("unhold POSKEEP", chat=999)
check("stranger cannot unhold", b.load_state()["held"] == ["POSKEEP"])

b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
old_copy = b.load_state(); typed("hold LATE")
b.send_daily_summary(old_copy)
check("a hold typed while the daily summary is sending is not lost", "LATE" in b.load_state()["held"])
_save = b.save_state; b.save_state = lambda state: None          # the disk refuses the write
msgs.clear(); typed("hold NOSAVE")
b.save_state = _save
check("a hold that could not be saved is not reported as on hold",
      "NOT saved" in msgs[-1] and "NOSAVE" not in b.load_state()["held"])

# --- market calendar, wired into the bot
b.market_calendar.DAYS_FILE = os.path.abspath("market_days.json")
def ist(y, mo, d, h, m): return b.IST.localize(datetime.datetime(y, mo, d, h, m))
msgs.clear(); typed("openday 2099-01-03 18:00 19:00", chat=999)
check("stranger cannot open a day", not msgs and b.market_calendar.load_days() == {})
typed("openday 2099-01-03 18:00 19:00")
check("openday typed in Telegram is saved", "OPEN" in msgs[-1] and "2099-01-03" in b.market_calendar.load_days())
check("no daily summary on a holiday", not b.summary_due(ist(2026, 12, 25, 16, 0)))
check("daily summary at 3:45 on a normal day", b.summary_due(ist(2026, 12, 24, 15, 45)))
check("late session: no summary before it ends", not b.summary_due(ist(2099, 1, 3, 16, 0)))
check("late session: summary after it ends", b.summary_due(ist(2099, 1, 3, 19, 20)))

# --- automatic login, trading days only
class AutoBroker:
    name = "mStock"; can_auto_login = True; logged_in = True; calls = 0; token = "tok"
    def auto_login(self):
        self.calls += 1
        return self.token
    def login_prompt(self): return None
def clock(day, h, m): return b.IST.localize(datetime.datetime(2026, 12, day, h, m))
ab = AutoBroker(); b.broker_client = ab; b._last_autologin_try = 0.0
b.daily_login_if_due(clock(24, 8, 59))
check("no daily login before 9:00", ab.calls == 0)
s = b.load_state(); s["last_login_date"] = "2000-01-01"; b.save_state(s)
b.daily_login_if_due(clock(25, 9, 0)); b.daily_login_if_due(clock(26, 9, 0))
check("no automatic login on a holiday or a Saturday", ab.calls == 0)
msgs.clear(); b.daily_login_if_due(clock(24, 9, 0))
check("logs in on a trading day even though it looks logged in", ab.calls == 1 and "Login Successful" in msgs[-1])
today = datetime.datetime.now(b.IST).strftime("%Y-%m-%d")
s = b.load_state(); s["last_login_date"] = "2026-12-28"; b.save_state(s)
b._last_autologin_try = 0.0
b.daily_login_if_due(clock(28, 10, 0))
check("only one login a day", ab.calls == 1)
ab.token = None; msgs.clear(); b._last_autologin_try = 0.0
b.daily_login_if_due(clock(29, 9, 0))
check("a failed login is reported", ab.calls == 2 and "login failed" in msgs[-1])
b.daily_login_if_due(clock(29, 9, 1))
check("no retry inside 10 minutes", ab.calls == 2)

# --- ETFs and gold bonds are never auto-sold
sold_orders = []
class EtfBroker:
    name = "mStock"; logged_in = True
    def holdings(self):
        def row(s, isin): return {"tradingsymbol": s, "isin": isin, "quantity": 10, "pnl": 900.0, "last_price": 200}
        return [row("NIFTYBEES", "INF204KB14I2"), row("SGBX", "IN0020200104"), row("REALCO", "INE000A01001"), row("NOISINETF", "")]
    def positions(self):
        return {"net": [{"tradingsymbol": s, "product": "CNC", "exchange": "NSE", "quantity": 5, "unrealised": 900.0,
                         "last_price": 200} for s in ("GOLDBEES", "DAYCO")]}
    def place_order(self, sym, ex, qty, action):
        sold_orders.append(sym); return True, "ok"
b.broker_client = EtfBroker(); b.etf_symbols = lambda: {"GOLDBEES", "NOISINETF"}
s = b.load_state(); s["held"] = []; s["custom_sell"] = {"NIFTYBEES": {"type": "profit", "value": 100}}; s["autosell_sent"] = {}; b.save_state(s)
b.check_and_autosell_holdings()
check("only company shares are auto-sold, even if a sell rule names an ETF", sold_orders == ["REALCO", "DAYCO"])
sold_orders.clear(); s = b.load_state(); s["autosell_sent"] = {}; b.save_state(s)
b.etf_symbols = lambda: None
b.check_and_autosell_holdings()
check("no ETF list: sell only what the ISIN proves is a share", sold_orders == ["REALCO"])
msgs.clear(); b.etf_symbols = lambda: {"NIFTYBEES"}; b.handle_sell_command("setsell NIFTYBEES 500")
check("setsell on an ETF says it will not auto-sell", "ETF" in msgs[-1])

b.etf_symbols = _real_etf_symbols
class Reply:
    text = "Symbol,Underlying Asset\nNIFTYBEES,Nifty 50\n"
    def raise_for_status(self): pass
_get = b.requests.get
b.requests.get = lambda *a, **k: Reply(); b._etf_memo = None
check("reads the NSE ETF list", b.etf_symbols() == {"NIFTYBEES"})
def down(*a, **k): raise ConnectionError("down")
b.requests.get = down; b._etf_memo = None
check("NSE down: uses the saved copy", b.etf_symbols() == {"NIFTYBEES"})
os.remove(b.ETF_CACHE_FILE); b._etf_memo = None
check("NSE down and no saved copy: says it does not know", b.etf_symbols() is None)
b.requests.get = _get

# --- /hold by company name
with open(b.CACHE_FILE, "w", encoding="utf-8") as f:
    f.write("Company Name,Industry,Symbol,Series,ISIN Code\nLaurus Labs Ltd.,x,LAURUSLABS,EQ,i\n"
            "Vodafone Idea Ltd.,x,IDEA,EQ,i\nTata Consultancy Services Ltd.,x,TCS,EQ,i\nInfosys Ltd.,x,INFY,EQ,i\n"
            "Tata Steel Ltd.,x,TATASTEEL,EQ,i\nTata Power Co. Ltd.,x,TATAPOWER,EQ,i\n")
with open(b.NAMES_CACHE_FILE, "w", encoding="utf-8") as f:     # fresh, so tests never go online
    f.write("SYMBOL,NAME OF COMPANY, SERIES\nTINNARUBR,Tinna Rubber and Infrastructure Limited,EQ\n")
def held_after(text):
    s = b.load_state(); s["held"] = []; b.save_state(s); msgs.clear(); typed(text)
    return b.load_state()["held"]
check("a small company outside the Nifty 500", held_after("/hold tinna rubber") == ["TINNARUBR"])
check("half a word never matches a company", held_after("/hold laur") == ["LAUR"])
check("/hold laurus labs", held_after("/hold laurus labs") == ["LAURUSLABS"])
check("hold without slash, by symbol, still works", held_after("hold tcs infy") == ["INFY", "TCS"])
check("company name that differs from the symbol", held_after("/hold vodafone idea") == ["IDEA"])
check("several, with commas", held_after("/hold laurus labs, tata steel") == ["LAURUSLABS", "TATASTEEL"])
check("one-word start of a name", held_after("/Hold infosys") == ["INFY"])
check("ambiguous name holds nothing and says which", held_after("/hold tata") == [] and "TATAPOWER" in msgs[-1] and "TATASTEEL" in msgs[-1])
check("unknown two-word name adds no junk", held_after("/hold lauras lab") == [] and "not" in msgs[-1].lower())
held_after("/hold laurus labs"); typed("/unhold Laurus Labs")
check("/unhold by name", b.load_state()["held"] == [])
typed("/holds")
check("/holds works", "On hold" in msgs[-1])

# --- industry line in alerts
with open(b.CACHE_FILE, "w", encoding="utf-8") as f:
    f.write("Company Name,Industry,Symbol,Series,ISIN Code\nLaurus Labs Ltd.,Healthcare,LAURUSLABS,EQ,i\n")
check("alert shows the industry", b.industry_line("LAURUSLABS") == "● *Industry*: Healthcare\n")
check("unknown stock: no industry line", b.industry_line("NOPE") == "")

# --- MACD colour (words only)
check("MACD tick: gap 0.10% of price is green", b.macd_tick(1.0, 1000.0).startswith("🟢 Crossed over, strong"))
check("MACD tick: just under is amber", b.macd_tick(0.99, 1000.0).startswith("🟠 Crossed over, weak"))
check("MACD tick: CLEANMAX +0.03 on 1287 is amber", b.macd_tick(0.03, 1287.0).startswith("🟠"))
check("MACD tick: zero or below is red", b.macd_tick(0.0, 100.0).startswith("🔴") and b.macd_tick(-1, 100.0).startswith("🔴"))

# --- 5-minute follow-up
days = b.pd.date_range(end=b.datetime.datetime.now(b.IST).date() - b.datetime.timedelta(days=1), periods=260)
rising = b.pd.Series([100 + i for i in range(260)], index=days, dtype=float)
v = b.macd_rsi(rising, 400.0)
check("all-up series: RSI 100 and MACD above signal", round(v["rsi"]) == 100 and v["macd"] > v["signal"])
_tg = b.send_telegram_message
def queued(age):
    b.queue_recheck("TCS", rising, 400.0)
    s = b.load_state(); s["recheck"]["TCS"]["at"] = (b.datetime.datetime.now(b.IST) - b.datetime.timedelta(seconds=age)).isoformat(); b.save_state(s)
    msgs.clear()
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
queued(10); b.send_rechecks({"TCS": 401.0}, {"TCS": rising})
check("too soon: nothing sent, still queued", not msgs and "TCS" in b.load_state()["recheck"])
queued(300); b.send_rechecks({"TCS": 401.0}, {"TCS": rising})
check("after 5 minutes: one follow-up, then forgotten", len(msgs) == 1 and "Still crossed" in msgs[0] and "rising" in msgs[0] and not b.load_state()["recheck"])
queued(300); b.send_rechecks({"TCS": 50.0}, {"TCS": rising})
check("price collapses: says crossed back", "Crossed back" in msgs[0])
queued(300); b.send_rechecks({}, {})
check("no data: says so", "Could not get fresh data" in msgs[0])
queued(300); b.send_telegram_message = lambda text, reply_markup=None: False
b.send_rechecks({"TCS": 401.0}, {"TCS": rising})
check("Telegram down: kept for next scan", "TCS" in b.load_state()["recheck"])
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
queued(86400 * 2); b.send_rechecks({"TCS": 401.0}, {"TCS": rising})
check("old entry dropped silently", not msgs and not b.load_state()["recheck"])
queued(300); b.send_rechecks({"TCS": 401.0}, {"TCS": rising * float("nan")})
check("empty history: says so instead of crashing", len(msgs) == 1 and "Could not get fresh data" in msgs[0])
def queued_fund(flag):
    queued(300); s = b.load_state(); s["recheck"]["TCS"]["show_fundamentals"] = flag; b.save_state(s)
    b.send_rechecks({"TCS": 401.0}, {"TCS": rising})
queued_fund(True)
check("follow-up adds the company numbers the alert missed", "*Fundamentals*" in msgs[0])
queued_fund(False)
check("follow-up does not repeat them", "*Fundamentals*" not in msgs[0])
b.send_telegram_message = _tg

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
