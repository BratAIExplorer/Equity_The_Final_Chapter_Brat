"""
Offline tests for the mStock (Mirae Asset MAPS, Type A) broker. A fake HTTP layer stands in for the
real API: no network, no real orders.   Run from the project folder:  python tests/test_mstock.py
Reply shapes copied from https://tradingapi.miraeassetmaps.in/docs/v1/typeA/
"""
import os, sys, tempfile
os.environ["TELEGRAM_BOT_TOKEN"] = "dummy"
os.environ["TELEGRAM_ADMIN_ID"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
os.chdir(tempfile.mkdtemp())

from mstock_client import MstockClient, MstockConfig
from broker import make_broker

ok = True
def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

BASE = "https://api.miraeassetmaps.in/openapi/typea"

class Resp:
    def __init__(self, body=None, status=200, text=None):
        self.body, self.status_code, self.text = body, status, text if text is not None else ""
    def json(self):
        if self.body is None: raise ValueError("not json")
        return self.body

class FakeHttp:
    """routes: {(METHOD, '/path'): Resp | Exception | callable}"""
    def __init__(self, routes): self.routes, self.calls = routes, []
    def request(self, method, url, headers=None, data=None, timeout=None):
        path = url[len(BASE):] if url.startswith(BASE) else url
        self.calls.append({"method": method, "path": path, "headers": headers or {}, "data": data, "timeout": timeout, "url": url})
        r = self.routes[(method, path)]
        if isinstance(r, Exception): raise r
        return r() if callable(r) else r
    def paths(self): return [c["path"] for c in self.calls]

def ok_(data): return Resp({"status": "success", "data": data})
def err(msg, kind="MiraeException", status=200): return Resp({"status": "error", "message": msg, "error_type": kind, "data": None}, status)

CFG = dict(api_key="KEY", username="U1", password="P1")
def client(routes, **over):
    http = FakeHttp(routes)
    c = MstockClient(MstockConfig(**{**CFG, **over}), http=http)
    return c, http
def logged_in(routes, **over):
    c, http = client(routes, **over); c.access_token = "TOK"; c.logged_in = True; return c, http

SCRIPT_MASTER = (
    "instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange\n"
    "11377,11377,MAHABANK,BANK OF MAHARASHTRA,,,,0.01,1,EQ,EQ,NSE\n"
    "20877,20877,PSPPROJECT,PSP PROJECTS LIMITED,,,,0.05,1,EQ,EQ,NSE\n"
    "99999,1,WRONGEX,SAME TOKEN ON BSE,,,,0.05,1,A,A,BSE\n")

# --- 1. config comes from .env
env = {"MSTOCK_API_KEY": "K", "MSTOCK_USERNAME": "u", "MSTOCK_PASSWORD": "p"}
cfg = MstockConfig.from_env(env)
check("defaults match the docs", cfg.base_url == BASE and cfg.api_version == "1" and cfg.checksum == "L"
      and cfg.product == "CNC" and cfg.variety == "regular" and cfg.symbol_suffix == "-EQ" and cfg.auth_mode == "otp")
over = MstockConfig.from_env({**env, "MSTOCK_BASE_URL": "https://x.test/v2/", "MSTOCK_API_VERSION": "2", "MSTOCK_PRODUCT": "mtf",
                              "MSTOCK_SYMBOL_SUFFIX": "", "MSTOCK_TIMEOUT": "5", "MSTOCK_ORDER_VARIETY": "amo", "MSTOCK_CHECKSUM": "W"})
check(".env overrides every API detail", over.base_url == "https://x.test/v2" and over.api_version == "2" and over.product == "MTF"
      and over.symbol_suffix == "" and over.timeout == 5.0 and over.variety == "amo" and over.checksum == "W")
check("missing key -> not configured", MstockConfig.from_env({"MSTOCK_USERNAME": "u", "MSTOCK_PASSWORD": "p"}) is None)
check("OTP mode needs username and password", MstockConfig.from_env({"MSTOCK_API_KEY": "K"}) is None)
check("TOTP mode needs only the API key", MstockConfig.from_env({"MSTOCK_API_KEY": "K", "MSTOCK_AUTH_MODE": "totp"}) is not None)
for bad in ({"MSTOCK_AUTH_MODE": "sms"}, {"MSTOCK_TIMEOUT": "abc"}):
    try: MstockConfig.from_env({**env, **bad}); raised = False
    except ValueError: raised = True
    check(f"bad setting {list(bad)[0]} fails loudly", raised)

# --- 2. broker switch
check("BROKER defaults to mstock", type(make_broker(env)).__name__ == "MstockClient")
check("BROKER=mstock with no keys -> disabled", make_broker({"BROKER": "mstock"}) is None)
zk = {"BROKER": "zerodha", "ZERODHA_API_KEY": "a", "ZERODHA_API_SECRET": "b", "ZERODHA_CLIENT_ID": "c"}
check("BROKER=zerodha still works", type(make_broker(zk)).__name__ == "ZerodhaClient")
try: make_broker({"BROKER": "angel"}); raised = False
except ValueError: raised = True
check("unknown BROKER fails loudly", raised)

# --- 3. login, OTP mode
c, http = client({("POST", "/connect/login"): ok_({"ugid": "g", "cid": "C1"})})
prompt = c.login_prompt()
call = http.calls[0]
check("login posts username+password", call["data"] == {"username": "U1", "password": "P1"} and call["method"] == "POST")
check("login sends the API version header", call["headers"].get("X-Mirae-Version") == "1")
check("login call carries no Authorization header", "Authorization" not in call["headers"])
check("OTP prompt asks for the OTP", prompt and "OTP" in prompt)
check("timeout is passed on", call["timeout"] == 15.0)
c, _ = client({("POST", "/connect/login"): err("Invalid username or password (1)")})
check("failed login -> no prompt", c.login_prompt() is None)
c, _ = client({("POST", "/connect/login"): ConnectionError("down")})
check("network failure on login -> no prompt, no crash", c.login_prompt() is None)

c, http = client({("POST", "/session/token"): ok_({"access_token": "TOK1", "user_id": "538"})})
check("accepts 6-digit OTP text", c.looks_like_login_input("123456") and not c.looks_like_login_input("hello") and not c.looks_like_login_input("12"))
c2, _ = logged_in({})
check("a stray number is NOT an OTP while logged in and not asked", not c2.looks_like_login_input("1000"))
c2, _ = logged_in({("POST", "/connect/login"): ok_({})}); c2.login_prompt()
check("a number IS an OTP after a login was asked for", c2.looks_like_login_input("1000"))
tok = c.verify_request_token_and_login(" 123456 ")
check("OTP exchanged for session", tok == "TOK1" and c.logged_in and c.access_token == "TOK1")
check("after login the bot stops expecting a code", c.awaiting_code is False and not c.looks_like_login_input("123456"))
check("session call sends api_key, OTP and checksum",
      http.calls[0]["data"] == {"api_key": "KEY", "request_token": "123456", "checksum": "L"})
c, _ = client({("POST", "/session/token"): err("The entered OTP is incorrect.")})
check("wrong OTP -> no login", c.verify_request_token_and_login("111111") is None and not c.logged_in)
c, _ = client({("POST", "/session/token"): err("API is suspended/expired", "APIKeyException", 403)})
check("expired API key -> no login", c.verify_request_token_and_login("111111") is None and not c.logged_in)
c, _ = client({("POST", "/session/token"): Resp(None, 502, "<html>bad gateway</html>")})
check("non-JSON reply -> no login, no crash", c.verify_request_token_and_login("111111") is None)

# --- 4. login, TOTP mode (typed code)
c, http = client({("POST", "/session/verifytotp"): ok_({"access_token": "TOK2"}), ("POST", "/connect/login"): ok_({})}, auth_mode="totp")
check("TOTP prompt asks for the code", "TOTP" in c.login_prompt())
check("TOTP prompt warms the session first (avoids the cold 502)", http.paths() == ["/connect/login"])
check("TOTP exchanged for session", c.verify_request_token_and_login("654321") == "TOK2" and c.logged_in)
check("TOTP call sends api_key and totp", http.calls[-1]["data"] == {"api_key": "KEY", "totp": "654321"})
c, http = client({}, auth_mode="totp", username="", password="")
check("TOTP prompt without username/password makes no call", "TOTP" in c.login_prompt() and http.calls == [])

# --- 4b. TOTP code maker: official RFC 6238 test values (secret "12345678901234567890", SHA-1)
import base64
from mstock_client import totp_now
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
RFC = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471",
       1234567890: "89005924", 2000000000: "69279037", 20000000000: "65353130"}
check("RFC 6238 vectors, 8 digits", all(totp_now(RFC_SECRET, at=t, digits=8) == v for t, v in RFC.items()))
check("6-digit code is the last 6 of the 8-digit one", all(totp_now(RFC_SECRET, at=t) == v[-6:] for t, v in RFC.items()))
messy = " " + RFC_SECRET[:8].lower() + "-" + RFC_SECRET[8:16].lower() + " " + RFC_SECRET[16:].lower()
check("secret typed with spaces, dashes, lowercase still works", totp_now(messy, at=59) == "287082")
check("code keeps its leading zero", totp_now(RFC_SECRET, at=1111111109) == "081804")
check("code changes every 30 seconds", totp_now(RFC_SECRET, at=59) != totp_now(RFC_SECRET, at=60) and totp_now(RFC_SECRET, at=30) == totp_now(RFC_SECRET, at=59))
try: totp_now("not base32 !!", at=59); raised = False
except ValueError: raised = True
check("bad secret fails with a clear error", raised)
try:
    import pyotp
    check("agrees with pyotp (the library FinFlow uses)", all(totp_now(RFC_SECRET, at=t) == pyotp.TOTP(RFC_SECRET).at(t) for t in RFC))
except ImportError:
    print("SKIP pyotp cross-check (pyotp not installed)")

# --- 4c. automatic TOTP login
SECRET = RFC_SECRET
def auto_client(routes, now=59, **over):
    http = FakeHttp(routes)
    cfg = MstockConfig(**{**CFG, "auth_mode": "totp", "totp_secret": SECRET, **over})
    return MstockClient(cfg, http=http, clock=lambda: now), http
AUTO_OK = {("POST", "/connect/login"): ok_({}), ("POST", "/session/verifytotp"): ok_({"access_token": "AUTOTOK"})}
c, http = auto_client(AUTO_OK)
check("auto-login is available with TOTP mode + secret", c.can_auto_login is True)
tok = c.auto_login()
check("auto-login returns the session token and logs in", tok == "AUTOTOK" and c.logged_in and c.access_token == "AUTOTOK")
check("warm-up login comes BEFORE verifytotp", http.paths() == ["/connect/login", "/session/verifytotp"])
check("verifytotp gets the code made from the secret", http.calls[1]["data"] == {"api_key": "KEY", "totp": "287082"})
check("warm-up sends username and password", http.calls[0]["data"] == {"username": "U1", "password": "P1"})
c, _ = client({}, auth_mode="otp", totp_secret=SECRET)
check("no auto-login in OTP mode, secret or not", c.can_auto_login is False and c.auto_login() is None)
c, _ = client({}, auth_mode="totp")
check("no auto-login without a secret", c.can_auto_login is False and c.auto_login() is None)
c, http = auto_client({("POST", "/connect/login"): err("busy", "MiraeException", 503), ("POST", "/session/verifytotp"): ok_({"access_token": "T3"})})
check("a failed warm-up does not stop the login attempt", c.auto_login() == "T3")
c, http = auto_client({("POST", "/connect/login"): ok_({}), ("POST", "/session/verifytotp"): err("Please enter correct TOTP")})
check("rejected code -> no login, no crash", c.auto_login() is None and not c.logged_in)
c, http = auto_client({("POST", "/session/verifytotp"): ok_({"access_token": "T4"})}, username="", password="")
check("no username/password -> no warm-up, still tries", c.auto_login() == "T4" and http.paths() == ["/session/verifytotp"])
c, http = auto_client({("POST", "/connect/login"): ConnectionError("down"), ("POST", "/session/verifytotp"): ConnectionError("down")})
check("network down -> no login, no crash", c.auto_login() is None)
shown = repr(MstockConfig(api_key="APIKEY123", username="user1", password="PASSWORD123", totp_secret=SECRET))
check("printing the config hides secret, password and API key", SECRET not in shown and "PASSWORD123" not in shown and "APIKEY123" not in shown)

# --- 4d. TOTP secret from .env
env_t = {"MSTOCK_API_KEY": "K", "MSTOCK_AUTH_MODE": "totp", "MSTOCK_TOTP_SECRET": " " + RFC_SECRET.lower() + " ", "MSTOCK_USERNAME": "u", "MSTOCK_PASSWORD": "p"}
cfg_t = MstockConfig.from_env(env_t)
check("MSTOCK_TOTP_SECRET is read and tidied", cfg_t.totp_secret == RFC_SECRET)
try: MstockConfig.from_env({**env_t, "MSTOCK_TOTP_SECRET": "!!not-base32!!"}); raised = False
except ValueError: raised = True
check("a bad secret stops the bot at start-up", raised)
check("no secret -> manual TOTP still possible", MstockConfig.from_env({"MSTOCK_API_KEY": "K", "MSTOCK_AUTH_MODE": "totp"}).totp_secret == "")

# --- 4f. hardening found by the adversarial review
for bad_t in ("0", "-5", "nan", "inf"):
    try: MstockConfig.from_env({"MSTOCK_API_KEY": "K", "MSTOCK_USERNAME": "u", "MSTOCK_PASSWORD": "p", "MSTOCK_TIMEOUT": bad_t}); raised = False
    except ValueError: raised = True
    check(f"MSTOCK_TIMEOUT={bad_t} is refused at start-up", raised)
c, http = client({})
c.logged_in = True
for bad_q in (None, "abc", float("nan"), float("inf"), 0, -3):
    okk, msg = c.place_order("TCS", "NSE", bad_q, "BUY")
    check(f"bad quantity {bad_q!r} is refused, not a crash", okk is False and http.calls == [])
okk, _ = c.place_order("", "NSE", 1, "BUY")
check("empty symbol is refused", okk is False and http.calls == [])
c, http = client({("GET", "/portfolio/holdings"): ok_([None, "x", {"quantity": float("inf"), "instrument_token": 11377},
                  {"quantity": 5, "instrument_token": 11377, "average_price": 100, "last_price": float("nan")}]),
                  ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
                  ("GET", "/portfolio/positions"): ok_({"net": [None, {"tradingsymbol": "TCS", "quantity": float("nan")}]})})
c.logged_in = True
rows = c.holdings()
check("malformed holdings rows are skipped, no crash", all(isinstance(r, dict) for r in rows) and all(r["pnl"] == r["pnl"] for r in rows))
check("NaN price gives profit 0, never NaN", all(r["pnl"] == 0.0 for r in rows if r["last_price"] != r["last_price"] or r["last_price"] == 0))
check("malformed positions rows are skipped, no crash", isinstance(c.positions()["net"], list))

# --- 4e. series suffixes (-BE, -XT ...) are stripped so names match the bot's rules
c, _ = client({})
check("series suffixes are stripped from symbols", all(c._plain(s) == "XYZ" for s in ("XYZ", "xyz-eq", "XYZ-BE", "XYZ-XT", "XYZ-BZ")))

# --- 5. session check
c, http = logged_in({("GET", "/user/fundsummary"): ok_([{"SEG": "A"}])})
check("good session stays logged in", c.validate_session() is True)
check("authorised calls carry token KEY:TOKEN", http.calls[0]["headers"]["Authorization"] == "token KEY:TOK")
c, _ = logged_in({("GET", "/user/fundsummary"): err("Invalid request. Please try again.", "TokenException", 401)})
check("expired token logs out", c.validate_session() is False and not c.logged_in)
c, _ = logged_in({("GET", "/user/fundsummary"): err("Invalid request. Please try again.", "TokenException", 200)})
check("token error even on HTTP 200 logs out", c.validate_session() is False)
c, _ = logged_in({("GET", "/user/fundsummary"): ConnectionError("blip")})
check("network blip keeps the login", c.validate_session() is True)
c, _ = client({})
check("no token -> not logged in", c.validate_session() is False)
c, _ = client({}); c.restore_session("SAVED")
check("restore_session loads the saved token", c.access_token == "SAVED")

# --- 6. orders
def order_routes(resp): return {("POST", "/orders/regular"): resp}
c, http = logged_in(order_routes(ok_({"order_id": "1131241001100"})))
good, msg = c.place_order("BIOCON-EQ", "NSE", 7, "BUY")
d = http.calls[0]["data"]
check("order accepted, id reported", good and "1131241001100" in msg)
check("order is a CNC market order with -EQ symbol",
      d == {"tradingsymbol": "BIOCON-EQ", "exchange": "NSE", "transaction_type": "BUY", "order_type": "MARKET",
            "quantity": "7", "product": "CNC", "validity": "DAY", "price": "0"})
http.calls.clear(); c.place_order("biocon", "nse", 1, "sell")
check("plain / lowercase symbol is normalised", http.calls[0]["data"]["tradingsymbol"] == "BIOCON-EQ" and http.calls[0]["data"]["transaction_type"] == "SELL")
c, http = logged_in({("POST", "/orders/amo"): ok_({"order_id": "9"})}, variety="amo", product="MTF", symbol_suffix="")
c.place_order("TCS-EQ", "NSE", 1, "BUY")
check("variety, product and suffix follow .env", http.calls[0]["path"] == "/orders/amo" and http.calls[0]["data"]["product"] == "MTF"
      and http.calls[0]["data"]["tradingsymbol"] == "TCS")
c, _ = logged_in(order_routes(err("System is not connected to NSE Equity market", "InputException")))
good, msg = c.place_order("TCS", "NSE", 1, "BUY")
check("HTTP 200 with status=error is a failure", good is False and "not connected" in msg)
c, _ = logged_in(order_routes(ok_({})))
check("reply without order id is a failure", c.place_order("TCS", "NSE", 1, "BUY")[0] is False)
c, _ = logged_in(order_routes(ConnectionError("down")))
check("network error on order is a failure, not a crash", c.place_order("TCS", "NSE", 1, "BUY")[0] is False)
import requests as _rq
for label, route in (("timeout", _rq.Timeout("slow")), ("dropped connection", ConnectionError("reset")),
                     ("garbled reply", Resp(None, 502, "<html>bad gateway</html>"))):
    c, _ = logged_in(order_routes(route))
    good, msg = c.place_order("TCS", "NSE", 1, "SELL")
    check(f"{label} on an order is marked UNCERTAIN, not plain failure", good is False and msg.startswith("UNCERTAIN:") and "Check your mStock app" in msg)
# the 21-Dec "Auto-Sell Failed: HTTP 200" bug: mStock said HTTP 200 but not in a shape we read
for label, body in (("no message", {"status": "error", "data": None}), ("odd status", {"status": "Success", "data": {"order_id": "5"}}),
                    ("a two-item list", [{"status": "success"}, {"status": "error"}]), ("empty dict", {})):
    c, _ = logged_in(order_routes(Resp(body, 200)))
    good, msg = c.place_order("TCS", "NSE", 1, "SELL")
    check(f"HTTP 200 with {label} is UNCERTAIN, and says what came back", good is False and msg.startswith("UNCERTAIN:")
          and "HTTP 200" in msg and ("list" in msg or "keys" in msg))
c, _ = logged_in(order_routes(err("RMS: FUND LIMIT INSUFFICIENT")))
check("a clear rejection is NOT marked uncertain", not c.place_order("TCS", "NSE", 1, "BUY")[1].startswith("UNCERTAIN"))
c, _ = logged_in(order_routes(err("Invalid request.", "TokenException", 401)))
check("an auth rejection is NOT marked uncertain", not c.place_order("TCS", "NSE", 1, "BUY")[1].startswith("UNCERTAIN"))
c, http = client(order_routes(ok_({"order_id": "1"})))
check("no order when logged out", c.place_order("TCS", "NSE", 1, "BUY")[0] is False and http.calls == [])
c, http = logged_in(order_routes(ok_({"order_id": "1"})))
check("bad side is refused", c.place_order("TCS", "NSE", 1, "HOLD")[0] is False)
check("zero quantity is refused", c.place_order("TCS", "NSE", 0, "BUY")[0] is False and http.calls == [])

# --- ISIN is passed on, so auto-sell can tell an ETF from a share
c, http = logged_in({("GET", "/portfolio/holdings"): ok_([{"quantity": 2, "instrument_token": 1, "isin": "INF204KB14I2"}]),
                     ("GET", "/portfolio/positions"): ok_({"net": []})})
c._tickers = {1: "NIFTYBEES"}
check("holdings carry the ISIN", c.holdings()[0]["isin"] == "INF204KB14I2")

# --- 7. holdings: company name -> ticker via script master, P&L worked out here
HOLD = [
    {"tradingsymbol": "BANK OF MAHARASHTRA", "instrument_token": 11377, "quantity": 10, "average_price": 30, "last_price": 84.7, "pnl": 0},
    {"tradingsymbol": "PSP PROJECTS LIMITED", "instrument_token": 20877, "quantity": 100, "average_price": 0, "last_price": 774.75, "pnl": 0},
    {"tradingsymbol": "MYSTERY LTD", "instrument_token": 123456789, "quantity": 5, "average_price": 10, "last_price": 500, "pnl": 0},
    {"tradingsymbol": "SOLD OUT LTD", "instrument_token": 11377, "quantity": 0, "average_price": 10, "last_price": 500, "pnl": 0},
]
c, http = logged_in({("GET", "/portfolio/holdings"): ok_(HOLD),
                     ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER)})
rows = {r["tradingsymbol"]: r for r in c.holdings()}
check("holding gets its ticker, not its company name", "MAHABANK" in rows and "BANK OF MAHARASHTRA" not in rows)
check("holding P&L = (last - average) x qty", rows["MAHABANK"]["pnl"] == 547.0 and rows["MAHABANK"]["quantity"] == 10)
check("no cost price -> P&L 0, never a false profit", rows["PSPPROJECT"]["pnl"] == 0.0)
check("unknown instrument is skipped, not guessed", len(rows) == 2)
c.holdings()
check("script master is downloaded once", http.paths().count("/instruments/scriptmaster") == 1)
c, http = logged_in({("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): ConnectionError("down")})
check("script master failure -> holdings skipped, no crash", c.holdings() == [])
c.holdings()
check("failed script master is not hammered", http.paths().count("/instruments/scriptmaster") == 1)
c, _ = logged_in({("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): err("Invalid request.", "TokenException", 401)})
check("script master error JSON is not read as data", c.holdings() == [])

# --- 8. positions
POS = {"net": [
    {"tradingsymbol": "YESBANK", "exchange": "NSE", "product": "", "quantity": 100, "average_price": 19.05, "last_price": 27.65, "unrealised": 0},
    {"tradingsymbol": "IDEA-EQ", "exchange": "NSE", "product": "CNC", "quantity": 4, "average_price": 100, "last_price": 16.55},
    {"tradingsymbol": "FLAT", "exchange": "NSE", "product": "", "quantity": 0, "average_price": 10, "last_price": 50},
    {"tradingsymbol": "NIFTYCE", "exchange": "NFO", "product": "NRML", "quantity": 50, "average_price": 10, "last_price": 90}],
    "day": None}
c, _ = logged_in({("GET", "/portfolio/positions"): ok_(POS)})
net = {p["tradingsymbol"]: p for p in c.positions()["net"]}
check("position P&L = (last - average) x qty", round(net["YESBANK"]["unrealised"], 2) == 860.0)
check("blank product is read as CNC (bot places CNC only)", net["YESBANK"]["product"] == "CNC")
check("a real product is kept (F&O stays F&O)", net["NIFTYCE"]["product"] == "NRML" and net["NIFTYCE"]["exchange"] == "NFO")
check("-EQ stripped so names match the bot's rules", "IDEA" in net and net["IDEA"]["unrealised"] < 0)
check("flat position has no profit to sell", net["FLAT"]["unrealised"] == 0.0)
c, _ = logged_in({("GET", "/portfolio/positions"): ok_({"net": None, "day": None})})
check("empty positions reply is fine", c.positions() == {"net": []})

# --- 9. whole bot flow with the real client on a fake API
import macd_excel_bot as b
msgs = []
b.send_telegram_message = lambda text, reply_markup=None: msgs.append(text) or True
c, http = logged_in({
    ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
    ("GET", "/portfolio/positions"): ok_({"net": [], "day": None}),
    ("POST", "/orders/regular"): ok_({"order_id": "77"})})
b.broker_client = c
b.check_and_autosell_holdings()
sells = [x for x in http.calls if x["path"] == "/orders/regular"]
check("auto-sell fires on the Rs.547 holding, once", len(sells) == 1)
check("auto-sell order names the ticker and the full quantity",
      sells and sells[0]["data"]["tradingsymbol"] == "MAHABANK-EQ" and sells[0]["data"]["quantity"] == "10"
      and sells[0]["data"]["transaction_type"] == "SELL")
check("Telegram names mStock, not Zerodha", any("mStock" in m for m in msgs) and not any("Zerodha" in m for m in msgs))

# an order that got no clear answer must not be sent again by the 10-second loop
msgs.clear()
c, http = logged_in({
    ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
    ("GET", "/portfolio/positions"): ok_({"net": [], "day": None}),
    ("POST", "/orders/regular"): _rq.Timeout("slow")})
b.broker_client = c
st = b.load_state(); st.get("autosell_sent", {}).pop("MAHABANK", None); b.save_state(st)   # forget the earlier sale
b.sell_retry_after.clear()
b.check_and_autosell_holdings()
b.sell_retry_after.clear()                      # pretend the 10-minute wait is over
b.check_and_autosell_holdings()
tries = [x for x in http.calls if x["path"] == "/orders/regular"]
check("timed-out auto-sell is NOT sent a second time", len(tries) == 1)
check("user is told to check mStock", any("UNCERTAIN" in m and "Auto-Sell UNCLEAR: MAHABANK" in m and "NOT try again today" in m for m in msgs))

# same for an unreadable HTTP 200 reply (the 21-Dec bug): one try only, never a second sell
msgs.clear()
c, http = logged_in({
    ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
    ("GET", "/portfolio/positions"): ok_({"net": [], "day": None}),
    ("POST", "/orders/regular"): Resp({"status": "error", "data": None}, 200)})
b.broker_client = c
st = b.load_state(); st.get("autosell_sent", {}).pop("MAHABANK", None); b.save_state(st)
b.sell_retry_after.clear()
b.check_and_autosell_holdings()
b.sell_retry_after.clear()
b.check_and_autosell_holdings()
tries = [x for x in http.calls if x["path"] == "/orders/regular"]
check("unreadable HTTP 200 auto-sell is NOT sent a second time", len(tries) == 1)
check("user is told to check mStock after an unreadable reply", any("UNCERTAIN" in m and "Check your mStock app" in m for m in msgs))

# the 21-Dec root cause: holding already sold today (shows as -qty CNC position) must not be sold again
def sold_today_run(sold_qty):
    c, http = logged_in({
        ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
        ("GET", "/portfolio/positions"): ok_({"net": [{"tradingsymbol": "MAHABANK-EQ", "exchange": "NSE", "product": "CNC",
                                                       "quantity": -sold_qty, "average_price": 80, "last_price": 84.7}], "day": None}),
        ("POST", "/orders/regular"): ok_({"order_id": "78"})})
    b.broker_client = c
    st = b.load_state(); st.get("autosell_sent", {}).pop("MAHABANK", None); b.save_state(st)
    b.sell_retry_after.clear()
    b.check_and_autosell_holdings()
    return [x for x in http.calls if x["path"] == "/orders/regular"]
check("holding fully sold earlier today is NOT sold again", sold_today_run(10) == [])
part = sold_today_run(4)
msgs.clear()
c, http = logged_in({
    ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
    ("GET", "/portfolio/positions"): ok_({"net": [], "day": None}),
    ("POST", "/orders/regular"): err("RMS: SCRIP LIMIT INSUFFICIENT BY-10 AND AVAILABLE QTY IS - 0", "InputException")})
b.broker_client = c
st = b.load_state(); st.get("autosell_sent", {}).pop("MAHABANK", None); b.save_state(st)
b.sell_retry_after.clear()
b.check_and_autosell_holdings()
check("a clear rejection alert has a headline, the reason and the next step",
      any("Auto-Sell NOT done: MAHABANK" in m and "SCRIP LIMIT" in m and "nothing was sold" in m and "10 minutes" in m for m in msgs))

# a stock rejected again and again: stop after 2 tries a day, and say so once
msgs.clear()
b.sell_retry_after.clear(); b.check_and_autosell_holdings()      # 2nd rejection today
b.sell_retry_after.clear(); b.check_and_autosell_holdings()      # pretend 10 min passed: must not try a 3rd time
tries = [x for x in http.calls if x["path"] == "/orders/regular"]
check("rejected stock: at most 2 tries a day", len(tries) == 2)
check("2nd rejection alert says the bot is giving up for today",
      len(msgs) == 1 and "giving up for today" in msgs[0] and "Auto-Sell NOT done: MAHABANK" in msgs[0])
b.sell_rejects.clear(); b.sell_retry_after.clear()
# Daily Summary must not list shares already sold today (same guard as auto-sell)
def summary_text(net, **changes):
    msgs.clear()
    c, _ = logged_in({
        ("GET", "/portfolio/holdings"): ok_([dict(h, **changes) for h in HOLD + [dict(HOLD[0], quantity=5)]]),   # same stock in two rows
        ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
        ("GET", "/portfolio/positions"): ok_({"net": net, "day": None})})
    b.broker_client = c
    b.send_daily_summary(b.load_state(), record=False)
    return "\n".join(msgs).split("Portfolio Snapshot")[-1]   # only the holdings part
sold10 = [{"tradingsymbol": "MAHABANK-EQ", "exchange": "NSE", "product": "CNC", "quantity": -10, "average_price": 80, "last_price": 84.7}]
txt = summary_text(sold10)
check("summary: sold-today shares are taken off (10 sold of 10+5 -> 5 left, one line)",
      txt.count("MAHABANK") == 1 and "MAHABANK** (Holding): 5 Qty" in txt)
txt = summary_text([])
check("summary: nothing sold today -> both rows listed as before", txt.count("MAHABANK") == 2)
check("summary: each line shows the current price", txt.count(f"Qty | Price: {b.format_rs(HOLD[0]['last_price'])} | P&L:") == 2)
check("summary: a missing price says N/A, not zero", summary_text([], last_price=0).count("| Price: N/A |") == 3)
check("holding partly sold today: only the rest is sold", len(part) == 1 and part[0]["data"]["quantity"] == "6")

# automatic TOTP login through the bot's own login trigger
msgs.clear()
c, http = auto_client(AUTO_OK)
b.broker_client = c
st = b.load_state(); st.pop("last_login_prompt_date", None); st.pop("broker_access_token", None); b.save_state(st)
check("bot sees that the broker can log in by itself", b.trigger_broker_login(force=False) is True)
st = b.load_state()
check("auto-login saves the token for restarts", st.get("broker_access_token") == "AUTOTOK" and st.get("last_login_date"))
check("auto-login tells Telegram, names mStock, says automatic",
      any("mStock" in m and "Successful" in m and "automatic" in m.lower() for m in msgs))
check("no code is asked for on Telegram", not any("Reply" in m or "reply" in m for m in msgs))

msgs.clear()
bad = {("POST", "/connect/login"): ok_({}), ("POST", "/session/verifytotp"): err("Please enter correct TOTP")}
c, http = auto_client(bad)
b.broker_client = c
st = b.load_state(); st.pop("last_autologin_fail_date", None); b.save_state(st)
check("failed auto-login reports False", b.trigger_broker_login(force=False) is False)
b.trigger_broker_login(force=False); b.trigger_broker_login(force=False)
fails = [m for m in msgs if "Automatic" in m or "automatic" in m]
check("a failing auto-login warns ONCE a day, not every scan", len(fails) == 1)
check("the warning tells the user how to fix it", fails and "login" in fails[0])
msgs.clear()
b.trigger_broker_login(force=True)
check("typing `login` after a failure falls back to asking for a code", any("TOTP" in m for m in msgs))

# a failed morning auto-login is retried on later scans, but not more often than the minimum gap
msgs.clear()
c, http = auto_client(bad)
b.broker_client = c
b._last_autologin_try = 0.0
b.retry_auto_login_if_needed()
n1 = len(http.calls)
b.retry_auto_login_if_needed()
check("retry runs when logged out with a secret", n1 > 0)
check("retry waits for the minimum gap (no hammering)", len(http.calls) == n1)
b._last_autologin_try = 0.0
c2, _ = auto_client(AUTO_OK); b.broker_client = c2
check("retry logs in once mStock is back", b.retry_auto_login_if_needed() is True and c2.logged_in)
c3, h3 = client({}); b.broker_client = c3
b._last_autologin_try = 0.0
b.retry_auto_login_if_needed()
check("no retry without a secret", h3.calls == [])

msgs.clear()
c, http = client({("POST", "/connect/login"): ok_({}), ("POST", "/session/token"): ok_({"access_token": "NEWTOK"})})
b.broker_client = c
b.trigger_broker_login(force=True)
check("login request sends the OTP prompt to Telegram", any("OTP" in m for m in msgs) and http.paths() == ["/connect/login"])
b.handle_text_message({"chat": {"id": 1}, "text": "482913"})
st = b.load_state()
check("OTP typed in Telegram logs the bot in", c.logged_in and st.get("broker_access_token") == "NEWTOK")
check("success message names mStock", any("mStock" in m and "Successful" in m for m in msgs))
n = len(http.calls); b.handle_text_message({"chat": {"id": 999}, "text": "111111"})
check("a stranger's OTP is ignored", len(http.calls) == n)

# --- 10. the read-only live check script
import mstock_check
READ_ROUTES = {**AUTO_OK, ("GET", "/user/fundsummary"): ok_([{"SEG": "A"}]),
               ("GET", "/portfolio/holdings"): ok_(HOLD), ("GET", "/instruments/scriptmaster"): Resp(None, 200, SCRIPT_MASTER),
               ("GET", "/portfolio/positions"): ok_(POS), ("GET", "/orders"): ok_([])}
out = []
c, http = auto_client(READ_ROUTES)
good = mstock_check.run_checks(c, say=out.append, ask=lambda _: "000000")
text = "\n".join(out)
check("check script passes on a healthy API", good is True and "PASS login" in text and "PASS holdings fields" in text)
check("check script lists the holding it understood", "MAHABANK" in text and "547" in text)
check("check script never places an order", not any(x["path"].startswith("/orders") and x["method"] != "GET" for x in http.calls))
check("check script only reads the order book", any(x["path"] == "/orders" and x["method"] == "GET" for x in http.calls))
check("check script prints no token, password or secret", "AUTOTOK" not in text and "P1" not in text and SECRET not in text)
thin = [{"tradingsymbol": "X", "instrument_token": 11377, "quantity": 5, "last_price": 10}]       # no average_price
c, _ = auto_client({**READ_ROUTES, ("GET", "/portfolio/holdings"): ok_(thin)})
out = []; mstock_check.run_checks(c, say=out.append, ask=lambda _: "")
check("check script flags a field mStock stopped sending", any("MISSING holdings fields: average_price" in l for l in out))
c, _ = auto_client({**READ_ROUTES, ("POST", "/session/verifytotp"): err("Please enter correct TOTP")})
out = []
check("check script fails cleanly when login fails", mstock_check.run_checks(c, say=out.append, ask=lambda _: "1") is False and any("FAIL" in l for l in out))

# --- 11. order book (read-only), from the docs' GET /orders example
BOOK = [{"order_id": "111", "status": "Complete", "status_message": None, "order_timestamp": "21-12-2026 09:16:01",
         "tradingsymbol": "BSE", "transaction_type": "SELL", "quantity": 6, "filled_quantity": 6, "average_price": 4317.1},
        {"order_id": "222", "status": "Rejected", "status_message": "RMS: FUND LIMIT INSUFFICIENT", "order_timestamp": "21-12-2026 09:16:02",
         "tradingsymbol": "MON100", "transaction_type": "SELL", "quantity": 20, "filled_quantity": 0, "average_price": 0},
        None, "junk"]
c, http = client({("GET", "/orders"): ok_(BOOK)})
c.logged_in = True
book = c.orders()
check("order book keeps real rows, skips junk", [o["order_id"] for o in book] == ["111", "222"])
check("order book shows status, side, filled and message", book[0]["status"] == "Complete" and book[0]["side"] == "SELL"
      and book[0]["filled"] == 6 and book[1]["status"] == "Rejected" and "FUND" in book[1]["message"])
check("order book is a read (GET /orders only)", http.paths() == ["/orders"] and http.calls[0]["method"] == "GET")
c, http = client({("GET", "/orders"): ok_(None)})
c.logged_in = True
check("empty order book is an empty list", c.orders() == [])
out = []
c, _ = auto_client({**READ_ROUTES, ("GET", "/orders"): ok_(BOOK)})
mstock_check.run_checks(c, say=out.append, ask=lambda _: "")
text = "\n".join(out)
check("check script lists today's orders", "PASS order book: 2" in text and "Rejected" in text and "FUND LIMIT" in text)
out = []
c, _ = auto_client({**READ_ROUTES, ("GET", "/orders"): ok_([])})
check("check script passes with no orders today", mstock_check.run_checks(c, say=out.append, ask=lambda _: "") is True and any("order book: 0" in l for l in out))

# --- 12. mStock wraps the order reply in a one-item list (seen live 2026-12-22 and 12-23)
def listed(row): return Resp([row])
c, _ = logged_in(order_routes(listed({"status": "success", "data": {"order_id": "555"}})))
check("list-wrapped order reply is read as accepted", c.place_order("BSE", "NSE", 5, "SELL") == (True, "Success: Order ID 555"))
c, _ = logged_in(order_routes(listed({"status": "error", "message": "RMS: qty not available", "data": None})))
done, why = c.place_order("BSE", "NSE", 5, "SELL")
check("list-wrapped refusal shows mStock's reason", not done and why == "RMS: qty not available")
c, _ = logged_in(order_routes(listed({"status": "success", "data": {}})))
done, why = c.place_order("BSE", "NSE", 5, "SELL")
check("success with no order_id is UNCERTAIN, never retried", not done and why.startswith("UNCERTAIN:"))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
