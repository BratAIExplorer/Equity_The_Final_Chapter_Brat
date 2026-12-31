"""
Company health colours for the Telegram alerts. Information only: nothing here can buy, sell or stop an alert.
Numbers are yearly figures from Yahoo (yfinance), fetched in the background and kept for 7 days.
Anything missing, old or broken shows as grey "n/a", never as a colour.

Check that Yahoo answers on this machine (read-only, no Telegram, no broker):
    python fundamentals.py CLEANMAX INFY
"""
import datetime
import json
import logging
import math
import os
import sys
import threading
import time
from urllib.parse import quote

logger = logging.getLogger("MACDBot")

CACHE_FILE = "fundamentals_cache.json"
CACHE_SECONDS = 7 * 86400
MAX_AGE_DAYS = 550      # yearly accounts older than about 18 months are not shown

GREEN, AMBER, RED, GREY = "🟢", "🟠", "🔴", "⚪"
WORDS = {GREEN: "Strong", AMBER: "Mixed", RED: "Weak"}

_lock = threading.Lock()
_slots = threading.Semaphore(3)     # be gentle with Yahoo: the price scan needs it too
_busy = set()

def _num(table, row, col):
    """One figure from a yfinance table, or None if it is not there."""
    try:
        value = float(table.at[row, col])
        return value if math.isfinite(value) else None
    except (KeyError, TypeError, ValueError):
        return None

def work_out(income, balance, today=None):
    """The five numbers from the yearly income statement and balance sheet; None if there is nothing usable."""
    today = today or datetime.date.today()
    # Yahoo often has no "TotalRevenue" row for NSE companies, only "OperatingRevenue".
    revenue = "TotalRevenue" if "TotalRevenue" in income.index else "OperatingRevenue"
    years = sorted((c for c in income.columns if _num(income, revenue, c) is not None
                    and _num(income, "NetIncome", c) is not None), reverse=True)
    if not years or (today - years[0].date()).days > MAX_AGE_DAYS:
        return None
    now = years[0]
    before = next((c for c in years[1:] if 350 <= (now - c).days <= 380), None)
    sales, profit = _num(income, revenue, now), _num(income, "NetIncome", now)
    old_sales = _num(income, revenue, before) if before is not None else None
    old_profit = _num(income, "NetIncome", before) if before is not None else None
    equity, debt = _num(balance, "StockholdersEquity", now), _num(balance, "TotalDebt", now)
    ebit, interest = _num(income, "EBIT", now), _num(income, "InterestExpense", now)
    return {
        "year_end": now.strftime("%b %Y"),
        "sales_growth": (sales / old_sales - 1) * 100 if old_sales and old_sales > 0 else None,
        "profit_growth": (profit / old_profit - 1) * 100 if old_profit and old_profit > 0 else None,
        "loss": profit < 0,
        "was_loss": old_profit is not None and old_profit <= 0,
        "roe": profit / equity * 100 if equity and equity > 0 else None,
        "debt_equity": debt / equity if debt is not None and equity and equity > 0 else None,
        "negative_equity": equity is not None and equity <= 0,
        "interest_cover": ebit / abs(interest) if ebit is not None and interest else None,
    }

def _high(value, green, amber):
    """More is better."""
    return GREY if value is None else GREEN if value >= green else AMBER if value >= amber else RED

def judge(n, lender):
    """(overall colour, [(colour, text), ...]). Banks and lenders skip debt and interest: borrowing is their business."""
    def show(value, form):
        return "n/a" if value is None else form.format(value)
    checks = [(_high(n["sales_growth"], 15, 5), "Sales " + show(n["sales_growth"], "{:+.1f}%"))]
    if n["loss"]:
        checks.append((RED, "Profit: made a loss"))
    elif n["was_loss"]:
        checks.append((AMBER, "Profit: loss last year, profit now"))
    else:
        checks.append((_high(n["profit_growth"], 15, 0), "Profit " + show(n["profit_growth"], "{:+.1f}%")))
    if n["negative_equity"]:
        checks.append((RED, "Owes more than it owns"))
    else:
        checks.append((_high(n["roe"], 15, 8), "ROE " + show(n["roe"], "{:.1f}%")))
    if not lender:
        d, c = n["debt_equity"], n["interest_cover"]
        if not n["negative_equity"]:
            checks.append((GREY if d is None else GREEN if d < 0.5 else AMBER if d <= 1.5 else RED,
                           "Debt/equity " + show(d, "{:.2f}")))
        checks.append((GREY if c is None else GREEN if c > 4 else AMBER if c >= 2 else RED,
                       "Interest cover " + show(c, "{:.1f}x")))
    colours = [colour for colour, _ in checks]
    if len(colours) - colours.count(GREY) < 3:
        overall = GREY              # too little to judge
    elif colours.count(RED) >= 2:
        overall = RED
    elif RED not in colours and colours.count(GREEN) >= (3 if lender else 4):
        overall = GREEN
    else:
        overall = AMBER
    return overall, checks

def _load():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

def cached(symbol):
    """The saved numbers if they are fresh, else None. Reads a local file only, never the internet."""
    try:
        entry = _load().get(symbol) or {}
        return entry["numbers"] if time.time() - entry.get("at", 0) < CACHE_SECONDS else None
    except (AttributeError, KeyError, TypeError):   # damaged entry
        return None

def fetch(symbol):
    import yfinance as yf
    ticker = yf.Ticker(f"{symbol}.NS")
    return work_out(ticker.get_income_stmt(), ticker.get_balance_sheet())

def _fetch_and_save(symbol):
    try:
        with _slots:
            numbers = fetch(symbol)
        if numbers is None:         # not saved, so the next alert tries again
            logger.warning(f"No usable fundamentals from Yahoo for {symbol}.")
            return
        with _lock:
            data = _load()
            data[symbol] = {"at": time.time(), "numbers": numbers}
            with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(CACHE_FILE + ".tmp", CACHE_FILE)
    except Exception as e:
        logger.warning(f"Could not get fundamentals for {symbol}: {e}")
    finally:
        _busy.discard(symbol)

def prefetch(symbol):
    """Start getting the numbers in the background and return at once, so an alert never waits for Yahoo."""
    try:
        if symbol in _busy or cached(symbol):
            return
        _busy.add(symbol)
        threading.Thread(target=_fetch_and_save, args=(symbol,), daemon=True).start()
    except Exception as e:
        _busy.discard(symbol)
        logger.warning(f"Could not start the fundamentals check for {symbol}: {e}")

def block(symbol, numbers, lender=False):
    """The lines for Telegram. Never raises."""
    link = f"  ↳ [See the company's numbers](https://www.screener.in/company/{quote(symbol, safe='')}/)\n"
    try:
        if numbers:
            overall, checks = judge(numbers, lender)
            lines = [f"📊 *Fundamentals*: {overall} {WORDS.get(overall, 'n/a (too little data)')} "
                     f"(year to {numbers['year_end']})\n"]
            lines += [f"  {colour} {text}\n" for colour, text in checks]
            if lender:
                lines.append("  Debt not checked: it is a financial company\n")
            return "".join(lines) + link
    except Exception as e:
        logger.warning(f"Could not show fundamentals for {symbol}: {e}")
    return f"📊 *Fundamentals*: {GREY} n/a\n" + link

if __name__ == "__main__":
    for name in sys.argv[1:] or ["CLEANMAX", "INFY"]:
        try:
            print(f"{name}\n{block(name, fetch(name))}")
        except Exception as e:
            print(f"{name}: FAILED, {type(e).__name__}: {e}\n")
