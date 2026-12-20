"""
Read-only check of the mStock connection. It places NO orders and prints no secrets.

Run on the server, from the bot folder, after .env is filled in:
    .venv/bin/python mstock_check.py

It logs in (by itself if MSTOCK_TOTP_SECRET is set, otherwise it asks you for the code), then shows what the
bot would see: session, holdings, positions, and whether mStock's replies have the fields the bot relies on.
Compare the output with the mStock docs: any FAIL or MISSING line is something to fix before real money.
"""
import sys

# Fields the bot reads from mStock's replies (names taken from the Type A docs)
HOLDING_FIELDS = {"instrument_token", "quantity", "average_price", "last_price"}
POSITION_FIELDS = {"tradingsymbol", "quantity", "average_price", "last_price", "product", "exchange"}


def _login(client, say, ask):
    if client.logged_in:
        return True
    token = client.auto_login() if client.can_auto_login else None
    if not token:
        if not client.login_prompt():
            say("FAIL login could not be started (see the log lines above)")
            return False
        token = client.verify_request_token_and_login(ask("Type the code (OTP or authenticator TOTP): "))
    say(("PASS" if token else "FAIL") + " login")
    return bool(token)


def _fields(client, say, path, label, expected):
    """Tell which expected fields the first real row lacks."""
    data = client._call("GET", path)
    rows = (data.get("net") if isinstance(data, dict) else data) or []
    if not rows:
        say(f"     {label}: none to inspect")
        return
    missing = sorted(expected - set(rows[0]))
    say(("PASS" if not missing else "MISSING") + f" {label} fields" + (f": {', '.join(missing)}" if missing else ""))


def run_checks(client, say=print, ask=input):
    """Returns True when every step passed. Never places an order."""
    ok = _login(client, say, ask)
    if not ok:
        return False
    session = client.validate_session()
    say(("PASS" if session else "FAIL") + " session check (fund summary)")
    ok &= session
    try:
        rows = client.holdings()
        say(f"PASS holdings read: {len(rows)} with a known ticker")
        for r in rows:
            say(f"     {r['tradingsymbol']}  qty {r['quantity']}  last {r['last_price']}  profit {r['pnl']}")
        _fields(client, say, "/portfolio/holdings", "holdings", HOLDING_FIELDS)
    except Exception as e:
        say(f"FAIL holdings: {e}")
        ok = False
    try:
        net = client.positions()["net"]
        say(f"PASS positions read: {len(net)}")
        for p in net:
            say(f"     {p['tradingsymbol']}  qty {p['quantity']}  product {p['product']}  profit {p['unrealised']}")
        _fields(client, say, "/portfolio/positions", "positions", POSITION_FIELDS)
    except Exception as e:
        say(f"FAIL positions: {e}")
        ok = False
    try:
        book = client.orders()
        say(f"PASS order book: {len(book)} today")
        for o in book:
            why = f"  ({o['message'][:80]})" if o["message"] else ""
            say(f"     {o['time']}  {o['side']} {o['tradingsymbol']}  {o['filled']}/{o['quantity']} filled  {o['status']}{why}")
    except Exception as e:
        say(f"FAIL order book: {e}")
        ok = False
    say("This check placed no orders." if ok else "Fix the FAIL lines first. This check placed no orders.")
    return bool(ok)


def main():
    from dotenv import load_dotenv
    load_dotenv()
    from broker import make_broker
    try:
        client = make_broker()
    except ValueError as e:
        print(f"FAIL .env setting: {e}")
        return 1
    if client is None or client.name != "mStock":
        print("FAIL mStock is not set up: check BROKER and the MSTOCK_* lines in .env")
        return 1
    return 0 if run_checks(client) else 1


if __name__ == "__main__":
    sys.exit(main())
