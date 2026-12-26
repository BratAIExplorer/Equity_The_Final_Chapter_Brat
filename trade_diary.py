"""
Trade diary (one CSV line per signal and per order) and the score / report made from it.
The diary only records: nothing here places or changes an order, and a write failure never stops one.
"""
import csv
import datetime
import html
import logging
import os

logger = logging.getLogger("TradeDiary")

DIARY_FILE = "trade_diary.csv"
FIELDS = ["date", "time", "event", "symbol", "qty", "price", "pnl", "result", "reason"]


def record(event, symbol, qty, price=None, pnl=None, result="", reason="", when=None):
    """event: SIGNAL | BUY | SELL. result: done | not_confirmed | refused | unclear (blank for a signal)."""
    try:
        when = when or datetime.datetime.now()
        new = not os.path.exists(DIARY_FILE)
        with open(DIARY_FILE, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            if new:
                writer.writeheader()
            writer.writerow({"date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M:%S"),
                             "event": event, "symbol": symbol, "qty": qty,
                             "price": "" if not price else round(price, 2),
                             "pnl": "" if pnl is None else round(pnl, 2),
                             "result": result, "reason": reason})
    except Exception as e:
        logger.error(f"Could not write the trade diary: {e}")


def rows():
    try:
        with open(DIARY_FILE, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.error(f"Could not read the trade diary: {e}")
        return []


def score(diary, since=None):
    """Counts for the lines dated after `since` (all lines if None). Only 'done' sales count as profit."""
    if since:
        first = since.strftime("%Y-%m-%d")
        diary = [r for r in diary if r["date"] > first]
    done = [r for r in diary if r["result"] == "done"]
    pnls = [float(r["pnl"]) for r in done if r["event"] == "SELL" and r["pnl"]]
    return {"signals": sum(r["event"] == "SIGNAL" for r in diary),
            "buys": sum(r["event"] == "BUY" for r in done),
            "sells": sum(r["event"] == "SELL" for r in done),
            "wins": sum(p > 0 for p in pnls),
            "losses": sum(p < 0 for p in pnls),
            "booked": round(sum(pnls), 2),
            "refused": sum(r["result"] == "refused" for r in diary),
            "not_confirmed": sum(r["result"] in ("not_confirmed", "unclear") for r in diary)}


def _lines(s):
    return [f"Signals: {s['signals']}",
            f"Bought: {s['buys']}  |  Sold: {s['sells']}",
            f"Winning sales: {s['wins']}  |  Losing sales: {s['losses']}",
            f"Booked profit/loss (estimate): Rs.{s['booked']:,.2f}",
            f"Refused orders: {s['refused']}  |  Not confirmed: {s['not_confirmed']}"]


def score_text(diary, now):
    week = score(diary, since=now - datetime.timedelta(days=7))
    return ("📒 *Weekly Score*\n\n*Last 7 days*\n" + "\n".join(_lines(week))
            + "\n\n*Since the diary began*\n" + "\n".join(_lines(score(diary)))
            + "\n\n_Before brokerage and taxes. Paper losses on shares you still hold are not included._")


def report_html(diary, now, health, holdings):
    """A single self-contained page. holdings: broker rows, or None if they could not be read."""
    e = lambda v: html.escape(str(v))

    def table(head, body):
        return ("<table><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in body) + "</table>")

    week = score(diary, since=now - datetime.timedelta(days=7))
    if holdings is None:
        held = "<p>Could not read holdings (not logged in).</p>"
    else:
        total = sum(h["pnl"] for h in holdings)
        held = (f"<p>Unrealised total: <b>Rs.{total:,.2f}</b></p>"
                + table(["Stock", "Qty", "Profit/loss (Rs.)"],
                        [[h["tradingsymbol"], h["quantity"], f"{h['pnl']:,.2f}"]
                         for h in sorted(holdings, key=lambda h: h["pnl"])]))
    trades = table([f.title() for f in FIELDS], [[r.get(f, "") for f in FIELDS] for r in reversed(diary[-100:])]) \
        if diary else "<p>No trades yet.</p>"
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Bot report</title><style>body{font:14px sans-serif;margin:16px}table{border-collapse:collapse;"
            "display:block;overflow-x:auto}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}</style>"
            f"<h1>Bot report, {e(now.strftime('%d %b %Y %H:%M'))}</h1>"
            "<h2>Health</h2>" + "".join(f"<p>{e(h)}</p>" for h in health)
            + "<h2>Last 7 days</h2>" + "".join(f"<p>{e(line)}</p>" for line in _lines(week))
            + "<h2>Holdings, worst first</h2>" + held
            + "<h2>Latest diary lines</h2>" + trades)
