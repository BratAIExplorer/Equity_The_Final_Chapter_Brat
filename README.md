# Brat Equity: daily MACD signal bot (NSE, Nifty 500)

Watches the Nifty 500, sends a Telegram alert when a stock in an uptrend crosses up, lets you buy
with one tap (mStock by default, Zerodha optional), and sells automatically at a profit target. **It can place real orders.**

Full rules: [PROJECT_MANIFEST.md](PROJECT_MANIFEST.md).

## Status (2026-12-21) and next steps

**Verified live on the server 2026-12-21:** automatic TOTP login, fund summary, holdings and positions reads
(`mstock_check.py`, all PASS, no orders placed). **Not yet verified live:** placing an order, the `-EQ` suffix.

**Built and tested on a pretend mStock API (no real order has been sent):**
alerts with Buy/Sell buttons, auto-sell at a 10% gain (or your own rule), daily report, watchman, mStock Type A
broker with every API detail in `.env`, daily login by SMS OTP, typed TOTP, or fully automatic TOTP, a
"may have gone through" guard so a timed-out order is never sent twice, and a read-only live check script.

**Next steps, in order:**
1. Done 2026-12-21: secret in the server `.env`, `mstock_check.py` passes (login, holdings, positions).
2. **Decide the auto-sell rule before the market opens.** It sells EVERY holding that is up 10% or more on what you paid, including long-term ones. Either accept that, or limit it to shares bought through the bot (small code change), or stop the bot (`pm2 stop brat-equity-bot`).
3. Send one small real order. If it is refused, change `MSTOCK_SYMBOL_SUFFIX` (`-EQ` or blank) in `.env`.
4. Only then leave auto-sell on for the whole account.
5. IP registration: the server's IP worked for reads, so it is probably not needed; confirm with mStock only if orders are refused.

## What it does

| Thing | Rule |
|---|---|
| When it scans | Monday to Friday, 9:15 AM to 3:30 PM IST, about every 5 minutes |
| Signal | Daily chart MACD cross, today or the previous trading day, price above 200 EMA |
| MACD colour in the alert (2026-12-31, built, not yet deployed) | 🟢 crossed, and the gap over the signal line is 0.10% of the price or more. 🟠 crossed, but the gap is under 0.10%. 🔴 MACD is at or below its signal line. Green means the cross is more likely to last, **not** that the trade makes money. Amber crosses still send an alert |
| Company health in the alert (2026-12-31, built, not yet deployed) | Sales, profit, return on equity (ROE), debt and interest cover, each 🟢 🟠 🔴, or ⚪ n/a if missing, plus one overall colour. Information only: it never buys, sells or stops an alert. See "Company health colours" below |
| Buy | Only when you tap Buy. Market order at the live price; quantity as shown in the alert |
| Auto-sell | **Every** holding/position in the broker account that is up 10% or more on cost |
| Your own sell rule | `setsell TCS 800` (profit), `setsell TCS @4200` (price), `clearsell TCS`, `sells` |
| Daily report | 3:45 PM IST: today's buys and sells, total booked profit, open holdings |
| Daily login | On trading days at 9:00 AM India time the bot logs in to mStock and tells you on Telegram. Weekends and holidays: tap Login if you want to be connected |
| Holidays | The bot stays quiet on weekends and NSE holidays. Special day: `openday 2027-10-29 18:00 19:00`. Shut a day: `closeday 2027-05-03`. Undo: `resetday 2027-05-03`. See: `days`. The holiday list is in `market_calendar.py` and ends with 2027 |
| ETFs | Auto-sell never sells ETFs or gold bonds, only company shares. Your Sell button still works on them |
| Hold | `/hold laurus labs` or `hold TCS INFY` (symbol or company name; commas between names) = auto-sell never touches these, until `/unhold TCS`. `holds` lists them. Your own Sell button still works |
| Trade diary | Every signal and order goes into `trade_diary.csv` on the server (not in GitHub) |
| Score and report | Friday 3:45 PM IST, or send `score`, or tap 📒 Score & Report: a score message plus a one-page report file (health, holdings worst first, latest trades) |
| Menu buttons (bottom of chat) | 📊 Check Status, 📈 Daily Summary, 🎯 Sell Rules, 🔑 Login. Read-only: they never buy or sell. Send `menu` if the buttons are hidden. |

Without broker details it only sends alerts: buttons and typed commands do nothing.

### Company health colours (2026-12-31, built, not yet deployed)

Yearly figures from Yahoo. The cut-offs are our judgement. They have not been tested on returns.

| Check | 🟢 | 🟠 | 🔴 |
|---|---|---|---|
| Sales growth in a year | 15% or more | 5% to under 15% | under 5% |
| Profit growth in a year | 15% or more | 0% to under 15%, or no profit last year but no loss now | profit fell, or a loss |
| ROE (profit on the owners' money) | 15% or more | 8% to under 15% | under 8%, or it owes more than it owns |
| Debt / equity | under 0.5 | 0.5 to 1.5 | over 1.5 |
| Interest cover (profit before interest and tax ÷ interest) | over 4 times | 2 to 4 times | under 2 times |

- **Overall:** 🔴 Weak = 2 or more reds. 🟢 Strong = no red and at least 4 greens (financial companies: all 3 green). 🟠 Mixed = everything else. ⚪ n/a = fewer than 3 checks have a number.
- Banks and other financial companies skip debt and interest cover, because borrowing is their business.
- The alert never waits for Yahoo. If the numbers are not ready, the alert shows ⚪ and the 5-minute check shows them if they have arrived. Numbers are kept for 7 days.
- The link opens Screener. It first shows the company alone: tap **View Consolidated** for the whole group. Its numbers may differ from Yahoo's.
- **Not verified:** that Yahoo gives these numbers on the server. What you must do: run `.venv/bin/python fundamentals.py CLEANMAX INFY` there. It only reads; it sends no message and no order.

## Settings (`.env`, never committed)

Copy [.env.example](.env.example) to `.env` and fill it in. It lists every setting with a comment.

```
TELEGRAM_BOT_TOKEN=
TELEGRAM_ADMIN_ID=          # your own numeric ID, not the bot's
BROKER=mstock               # mstock (default) or zerodha
MSTOCK_API_KEY=             # from trade.miraeassetmaps.in -> Trading APIs
MSTOCK_USERNAME=            # required in otp mode, recommended in totp mode
MSTOCK_PASSWORD=            # required in otp mode, recommended in totp mode
MSTOCK_AUTH_MODE=otp        # otp (SMS code) or totp. If TOTP is switched on in your mStock account, use totp
MSTOCK_TOTP_SECRET=         # optional: lets the bot log in by itself (see below)
```

The mStock API details (`MSTOCK_BASE_URL`, `MSTOCK_API_VERSION`, `MSTOCK_CHECKSUM`, `MSTOCK_PRODUCT`,
`MSTOCK_ORDER_VARIETY`, `MSTOCK_SYMBOL_SUFFIX`, `MSTOCK_TIMEOUT`) are also in `.env`, with the documented
values as defaults. Change one and restart the bot; no code edit is needed. A wrong `BROKER` or
`MSTOCK_AUTH_MODE` is refused at start-up and reported on Telegram.

## Logging in to mStock (every trading day)

mStock's token expires at midnight, so a new login is needed every trading day. Pick one:

| Mode | `.env` | What you do each morning |
|---|---|---|
| **Automatic** (recommended) | `MSTOCK_AUTH_MODE=totp` + `MSTOCK_TOTP_SECRET=` | Nothing. The bot makes its own 6-digit code and logs in at the first scan (about 9:15 AM IST), and says "Login Successful (automatic)" on Telegram |
| Manual TOTP | `MSTOCK_AUTH_MODE=totp`, secret left blank | Type `login`, then send the 6-digit code from your authenticator app |
| SMS OTP | `MSTOCK_AUTH_MODE=otp` | The bot asks on Telegram, mStock texts you an OTP, you reply with it. **Does not work if TOTP is switched on in your mStock account: no SMS is ever sent** |

`MSTOCK_TOTP_SECRET` is the long secret shown when TOTP was set up (letters A-Z and digits 2-7), **not** the
6-digit code. Treat it like a password: with it and the API key anyone can log in as you. It lives only in
`.env` on the server (never in GitHub), and the bot never prints it.

If the automatic login fails the bot warns you **once a day**, keeps retrying on each scan, and `login` falls
back to asking for the code. mStock is often in maintenance on weekends (login returns 403, 502 or 503): do not
change keys because of that, just retry on Monday.

Before trusting it with money, run the read-only check on the server. It logs in, lists holdings, positions and today's order book (Complete / Pending / Rejected, with the reason), and flags any field mStock stopped sending. It places **no** orders:

```bash
.venv/bin/python mstock_check.py
```

## Updating the server from GitHub

On the server, in the bot folder (keep `.env` there; it is not in GitHub):

```bash
git pull
nano .env            # add the MSTOCK_* lines once (see .env.example)
bash start_server.sh # installs requirements and restarts under PM2
```

Before `git pull`, note the running version with `git log --oneline -1`. **To roll back**, run
`git checkout <that commit>` then `bash start_server.sh` again. `.env` and the state file are not touched.

## Run on a Linux server

```bash
# files in one folder, .env next to them
bash start_server.sh
```

This starts the bot under PM2 as `brat-equity-bot` (restarts on crash and reboot) and adds the
watchman to cron. Run it again after changing code or `.env`.

```bash
pm2 logs brat-equity-bot      # what it is doing
pm2 restart brat-equity-bot
pm2 stop brat-equity-bot      # stops alerts AND auto-sell; the watchman will then warn you
```

Run only **one** copy anywhere: two copies send double alerts and can both try to sell.

## Knowing it works

| Message on Telegram | Meaning |
|---|---|
| "Signal Scanner Online" or "Started Online" | The bot just (re)started |
| "Bot health OK" (once a day, after 9:40 IST) | Scans are running |
| "BOT NOT WORKING" | No successful scan for 20 minutes (repeats hourly) |
| No "health OK" on a trading day | The whole server or Telegram may be down. Check it |

The watchman runs on the same server, so it cannot warn you if the server itself is off. It does
not check the broker login or the auto-sell thread.

## Safety behaviour

- Auto-sell sends **one** order per stock per day. A rejected order is retried after 10 minutes, **at most 2 tries per stock per day**; the 2nd rejection alert says the bot is giving up for today. (The count resets if the bot restarts.)
- Shares already sold today (they stay in holdings until settlement) are not sold again: auto-sell sells holding quantity minus today's sold quantity.
- The Daily Summary does not list shares already sold today either.
- If mStock's reply can't be read, the order may have gone through: the alert says **UNCLEAR**, and it is not retried that day.
- Alert headlines: ✅ *Auto-Sell SENT* (sent, not yet filled) · ❌ *Auto-Sell NOT done* (reason + retry in 10 min) · ⚠️ *Auto-Sell UNCLEAR* (check the app, no retry).
- After every order the bot reads mStock's order book (4 tries, 2 seconds apart) and says **BOUGHT / SOLD / DONE**, the rejection reason, or **NOT CONFIRMED**. NOT CONFIRMED: check your broker app; the trade is marked in the daily report and adds no profit.
- A repeat Buy or Sell tap for the same stock is ignored for 60 seconds, or 10 minutes if the first order's result is unknown. This memory is lost if the bot restarts.
- With Zerodha there is no order check: "Sell order sent" does not mean filled.
- Auto-sell ignores intraday, F&O and BSE positions.
- An alert Telegram refuses is sent again on the next scan.
- Signal, stop-loss and target alerts show the company's NSE industry (from the saved Nifty 500 list; left out if the stock is not in it).
- About 5 minutes after a daily signal alert (at the next scan), a follow-up shows whether MACD is still above its signal line (with the 🟢 🟠 🔴 colour, 2026-12-31, not yet deployed), whether it rose or fell, and RSI(14). Information only; it never buys or sells. No follow-up for alerts sent in the last minutes before the close.

## Known gaps (fix or accept before using real money)

- Shares bought yesterday and not yet delivered (T1) may not be auto-sold.
- A NOT CONFIRMED order is not checked again later.
- Old Buy buttons never expire, and there is no cap on order value.
- A network error at the moment of the daily login can leave the session unrestored.

## Limits of the report

- Profit figures are before brokerage and taxes.
- Only trades made through the bot (buttons and auto-sell) are listed, not trades made in the broker app.
- A second trade of the same stock and quantity on the same day is not listed again.
- Manual Sell of a stock not bought through the bot shows Rs.0 profit.

## Test (no real orders, no real messages)

```bash
python tests/test_bot.py
python tests/test_mstock.py     # mStock client, TOTP code maker (official RFC 6238 values), auto-login, check script
python tests/test_watchdog.py
python tests/test_diary.py
python tests/test_fundamentals.py   # company health colours
```

These use a pretend broker and a pretend mStock API. **Real mStock orders have not been tested: start small.**
Three things only a real order can settle (all fixable in `.env`):

- Whether mStock wants `INFY-EQ` or `INFY` on orders (`MSTOCK_SYMBOL_SUFFIX`; the docs show `-EQ`).
- Whether shares pledged as collateral, or `used_quantity` on a holding, can be sold in full.
- Whether mStock requires the server's IP to be registered before it accepts orders.

mStock has no slippage cap on market orders (Zerodha's `market_protection` has no equivalent here).
