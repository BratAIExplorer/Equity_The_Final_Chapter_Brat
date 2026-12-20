# Brat Equity: daily MACD signal bot (NSE, Nifty 500)

Watches the Nifty 500, sends a Telegram alert when a stock in an uptrend crosses up, lets you buy
with one tap (mStock by default, Zerodha optional), and sells automatically at a profit target. **It can place real orders.**

Full rules: [PROJECT_MANIFEST.md](PROJECT_MANIFEST.md).

## What it does

| Thing | Rule |
|---|---|
| When it scans | Monday to Friday, 9:15 AM to 3:30 PM IST, about every 6 minutes |
| Signal | Daily chart MACD cross, today or the previous trading day, price above 200 EMA |
| Buy | Only when you tap Buy. Market order at the live price; quantity as shown in the alert |
| Auto-sell | **Every** holding/position in the broker account at Rs.300 profit or more |
| Your own sell rule | `setsell TCS 800` (profit), `setsell TCS @4200` (price), `clearsell TCS`, `sells` |
| Daily report | 3:45 PM IST: today's buys and sells, total booked profit, open holdings |

Without broker details it only sends alerts: buttons and typed commands do nothing.

## Settings (`.env`, never committed)

Copy [.env.example](.env.example) to `.env` and fill it in. It lists every setting with a comment.

```
TELEGRAM_BOT_TOKEN=
TELEGRAM_ADMIN_ID=          # your own numeric ID, not the bot's
BROKER=mstock               # mstock (default) or zerodha
MSTOCK_API_KEY=             # from trade.miraeassetmaps.in -> Trading APIs
MSTOCK_USERNAME=
MSTOCK_PASSWORD=
MSTOCK_AUTH_MODE=otp        # otp (SMS code) or totp (authenticator app)
```

The mStock API details (`MSTOCK_BASE_URL`, `MSTOCK_API_VERSION`, `MSTOCK_CHECKSUM`, `MSTOCK_PRODUCT`,
`MSTOCK_ORDER_VARIETY`, `MSTOCK_SYMBOL_SUFFIX`, `MSTOCK_TIMEOUT`) are also in `.env`, with the documented
values as defaults. Change one and restart the bot; no code edit is needed. A wrong `BROKER` or
`MSTOCK_AUTH_MODE` is refused at start-up and reported on Telegram.

## Logging in to mStock (every trading day)

mStock's token expires at midnight, so the bot asks once a day:

1. The bot sends "mStock Login Required" on Telegram (OTP mode: mStock texts the OTP to your phone at the same moment).
2. You reply with the 4 to 8 digit code.
3. The bot says "mStock Login Successful". You can type `login` at any time to start again.

## Updating the server from GitHub

On the server, in the bot folder (keep `.env` there; it is not in GitHub):

```bash
git pull
nano .env            # add the MSTOCK_* lines once (see .env.example)
bash start_server.sh # installs requirements and restarts under PM2
```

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

- Auto-sell sends **one** order per stock per day. A rejected order is retried after 10 minutes.
- "Sell order sent" does not mean filled. **Check your broker app.** An order accepted but not filled is not retried that day.
- Auto-sell ignores intraday, F&O and BSE positions.
- An alert Telegram refuses is sent again on the next scan.

## Known gaps (fix or accept before using real money)

- Shares bought yesterday and not yet delivered (T1) may not be auto-sold.
- Order status is not checked after sending.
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
python tests/test_mstock.py
python tests/test_watchdog.py
```

These use a pretend broker and a pretend mStock API. **Real mStock orders have not been tested: start small.**
Three things only a real order can settle (all fixable in `.env`):

- Whether mStock wants `INFY-EQ` or `INFY` on orders (`MSTOCK_SYMBOL_SUFFIX`; the docs show `-EQ`).
- Whether shares pledged as collateral, or `used_quantity` on a holding, can be sold in full.
- Whether mStock requires the server's IP to be registered before it accepts orders.

mStock has no slippage cap on market orders (Zerodha's `market_protection` has no equivalent here).
