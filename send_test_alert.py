"""
Send ONE sample crossover alert (with all buttons) to your Telegram, so you can
see the layout without waiting for a real signal.

    python send_test_alert.py            -> sends the sample to Telegram
    python send_test_alert.py --print    -> only prints it here (no Telegram needed)

SAFETY
- Uses a made-up stock name, TESTSTOCK, which does not exist on NSE.
  Zerodha rejects any order for it, so pressing Buy/Sell cannot buy or sell a real share.
- Needs only TELEGRAM_BOT_TOKEN and TELEGRAM_ADMIN_ID in .env.
- The alert text below mirrors the real alert in macd_excel_bot.py (run_scan_cycle).
  If you change the real alert, update this sample too.
"""
import os
import sys

PRINT_ONLY = "--print" in sys.argv
if PRINT_ONLY:
    # macd_excel_bot refuses to import without Telegram settings; fake ones are fine for printing.
    os.environ.setdefault("TELEGRAM_BOT_TOKEN", "print-only")
    os.environ.setdefault("TELEGRAM_ADMIN_ID", "0")

import math
import macd_excel_bot as bot

SYMBOL = "TESTSTOCK"          # NOT a real stock. Keep it that way.
CMP = 540.00
CAPITAL = 25000
FIRST_TARGET, FINAL_TARGET, STOP_LOSS = 570.00, 640.00, 505.00

qty = math.floor(CAPITAL / CMP)
item = {
    "Symbol": SYMBOL,
    "Timeframe": "Daily",
    "CMP": CMP,
    "MACD Gap": 0.03,          # weak cross, so the sample shows amber
    "Crossover Date": "2026-01-01",
    "Days Since Crossover": 0,
    "Quantity": qty,
    "Invested Amount": qty * CMP,
    "First Target Price": FIRST_TARGET,
    "First Target EMA": "EMA 50",
    "Profit T1": (FIRST_TARGET - CMP) * qty,
    "Final Target Price": FINAL_TARGET,
    "Final Target EMA": "EMA 200",
    "Profit Final": (FINAL_TARGET - CMP) * qty,
    "Stop Loss Price": STOP_LOSS,
    "Stop Loss EMA": "EMA 20",
    "Risk Amount": (CMP - STOP_LOSS) * qty,
}

NUMBERS = {"year_end": "Mar 2026", "sales_growth": 20.0, "profit_growth": 8.0, "loss": False, "was_loss": False,
           "roe": 16.0, "debt_equity": 0.4, "negative_equity": False, "interest_cover": 1.5}   # made up

fr = bot.format_rs
tf = item["Timeframe"]
msg = (
    "🧪 *TEST ALERT - sample only, not a real signal*\n\n"
    f"📢 *New {tf} Bullish Signal Detected!*\n\n"
    f"● *Stock*: **{item['Symbol']}**\n"
    f"● *CMP*: {fr(item['CMP'])}\n"
    f"● *MACD*: {bot.macd_tick(item['MACD Gap'], item['CMP'])}\n"
    f"● *Crossover Date*: `{item['Crossover Date']}` ({item['Days Since Crossover']} days ago)\n"
    f"● *Quantity to Buy*: **{item['Quantity']}** (Capital: ₹25,000)\n"
    f"● *Invested Amount*: {fr(item['Invested Amount'])}\n\n"
    f"🎯 *First Target*: **{fr(item['First Target Price'])}** ({item['First Target EMA']})\n"
    f"  ↳ Expected Profit: {fr(item['Profit T1'])}\n"
    f"🎯 *Final Target*: **{fr(item['Final Target Price'])}** ({item['Final Target EMA']})\n"
    f"  ↳ Expected Profit: {fr(item['Profit Final'])}\n"
    f"🛑 *Stop Loss*: **{fr(item['Stop Loss Price'])}** ({item['Stop Loss EMA']})\n"
    f"  ↳ Risk Amount: {fr(item['Risk Amount'])}\n\n"
    f"{bot.fundamentals.block(SYMBOL, NUMBERS)}\n"
    f"💡 *Action*: If you buy it now at CMP of {fr(item['CMP'])}, these number of quantities ({item['Quantity']}), "
    f"the expected profit is {fr(item['Profit T1'])} (Target 1) or {fr(item['Profit Final'])} (Final Target) "
    f"with a stop loss of {fr(item['Stop Loss Price'])} basis the above conditions.\n\n"
    "_Buttons below are for the fake stock TESTSTOCK. No real order can be placed._"
)

t = f"{item['First Target Price']:.2f}:{item['Final Target Price']:.2f}:{item['Stop Loss Price']:.2f}"
reply_markup = {
    "inline_keyboard": [
        [
            {"text": f"🛒 Buy {qty} Qty", "callback_data": f"buy:{SYMBOL}:{qty}:{t}"},
            {"text": f"🛑 Sell {qty} Qty", "callback_data": f"sell:{SYMBOL}:{qty}"},
        ],
        [
            {"text": "➖ 50%", "callback_data": f"qty_half:{SYMBOL}:{qty}:{t}"},
            {"text": "➕ Double", "callback_data": f"qty_double:{SYMBOL}:{qty}:{t}"},
            {"text": "✏️ Custom", "callback_data": f"qty_custom:{SYMBOL}:{t}"},
        ],
    ]
}

if PRINT_ONLY:
    print(msg)
    print("\nButtons:")
    for row in reply_markup["inline_keyboard"]:
        for b in row:
            n = len(b["callback_data"].encode("utf-8"))
            print(f"  [{b['text']}]  -> {b['callback_data']}  ({n}/64 bytes)")
    sys.exit(0)

ok = bot.send_telegram_message(msg, reply_markup=reply_markup)
print("Sent. Check your Telegram." if ok else "FAILED. Check TELEGRAM_BOT_TOKEN / TELEGRAM_ADMIN_ID in .env and macd_bot.log.")
sys.exit(0 if ok else 1)
