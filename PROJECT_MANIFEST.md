# Project Manifest - MACD Crossover Scanning Bot

This document stores the exact conditions, mathematical parameters, and operational rules for the MACD Crossover Scanning Bot to ensure consistency and serve as a permanent memory for any future enhancements.

---

## 1. Core Bot Architecture & Files

*   **Main Engine**: `macd_excel_bot.py`
*   **Startup Launcher**: `LAUNCH_MACD_BOT.bat`
*   **Output Workbook**: `MACD_Signals.xlsx`
*   **State Tracker**: `macd_bot_state.json`
*   **One-off Scanner**: `run_one_off_scan.py`
*   **Test Alert**: `send_test_alert.py` sends one sample alert (fake stock TESTSTOCK, so no real order is possible) to Telegram; `--print` shows it without sending. Needs only the two Telegram values in `.env`.
*   **Company Health Colours**: `fundamentals.py` (added 2026-12-31, live since 2026-12-31). Saves its numbers in `fundamentals_cache.json` (not in git).

---

## 2. Universe & Scanning Conditions

*   **Universe**: All Nifty 500 stocks (downloaded dynamically from NSE India, cached locally in `nifty500_cache.csv`).
*   **Timeframe**: **Daily chart only** (1-day interval, 1 year lookback). The weekly scan is switched OFF (`ENABLE_WEEKLY_SCAN = False` in `macd_excel_bot.py`, changed 2026-12-16); set it to `True` to bring it back.
*   **Scan Cycle**: Loop runs every **5 minutes** during market hours.
*   **Market Hours**: Monday to Friday, **9:15 AM to 3:30 PM IST**.
*   **Idle Schedule**: Outside market hours, the bot sleeps in a low-overhead loop checking the clock every 1 minute.

---

## 3. Indicator & Crossover Logic

### MACD (12, 26, 9)
*   Calculated using standard Exponential Moving Averages (EMA) of the Close price.
*   `MACD Line = 12 EMA - 26 EMA`
*   `Signal Line = 9 EMA of MACD Line`
*   **Bullish Crossover**: MACD line crosses above the Signal Line.
*   **Recency Filter**: Post stocks whose bullish crossover is **day 0 (today) or day 1 (previous trading day)**, counting only from launch: crosses dated before `SIGNALS_FROM_DATE = 2026-12-16` are never posted. A crossover already alerted is not alerted again. (`MAX_DAYS_SINCE_CROSS = 1` in `macd_excel_bot.py`.)
*   **Bearish Drop**: If MACD crosses back below the Signal Line (bearish), the stock is dropped from the active list immediately, regardless of how recent the crossover was.
*   **Primary Trend Filter**: Only trigger crossovers if the stock is in a primary uptrend (CMP > 200 EMA AND 50 EMA > 200 EMA). Downtrend stocks are completely filtered out.

*   **MACD colour (2026-12-31, live since 2026-12-31)**: text only, in the signal alert and the 5-minute check. Gap = MACD minus Signal Line, as a % of the price. 🔴 gap is zero or below · 🟠 crossed, gap under 0.10% · 🟢 gap 0.10% or more (`MACD_GREEN_GAP_PERCENT = 0.10` in `macd_excel_bot.py`). Green means the cross is more likely to last, **not** that the trade makes money. Amber crosses still send an alert. Buy, sell and auto-sell rules are unchanged.

### Intraday LTP Integration (Date Alignment)
To accurately detect crossovers intraday:
*   The bot fetches live Last Traded Prices (CMP) in parallel from Yahoo Finance's chart API.
*   It aligns the live price with the current trading day. If yfinance downloads a raw row with `NaN` Close for the current trading day (common on Friday nights/weekends/intraday), the bot updates the close price of that candle rather than creating an empty or duplicated row.
*   This matches technical charting platforms (TradingView, Zerodha) exactly.

---

## 4. EMA Levels for Targets & Stop Loss

EMAs calculated on the daily series: **EMA 9, 20, 50, 100, 150, 200**.
EMAs used for Target & SL selection: **EMA 20, 50, 100, 150, 200** (EMA 9 is excluded).

### Target Candidates (EMAs above CMP)
*   **First Target**: Nearest EMA above CMP.
*   **Final Target**: Topmost EMA above CMP.
*   **Blue Sky Fallback**: If CMP is above all EMAs, set First Target = CMP * 1.05 (5% profit), Final Target = CMP * 1.15 (15% profit).

### Stop Loss Candidates (EMAs below CMP)
*   **Stop Loss**: Nearest EMA below CMP.
*   **Default Fallback**: If CMP is below all EMAs, set Stop Loss = CMP * 0.95 (5% SL).

---

## 5. Position Sizing & Financial Metrics

*   **Capital Allocated**: ₹25,000 per trade.
*   **Quantity ($Qty$)**: $floor(25,000 / CMP)$. If $Qty = 0$ (stock > ₹25,000), it is skipped.
*   **Invested Amount**: $Qty \times CMP$.
*   **Profit at First Target**: $(First Target - CMP) \times Qty$.
*   **Profit at Final Target**: $(Final Target - CMP) \times Qty$.
*   **Risk Amount**: $(CMP - Stop Loss) \times Qty$.

---

## 6. Output & Notification Rules

### Excel Auto-Capture
Excel workbook `MACD_Signals.xlsx` contains two sheets:
1.  **`Currently Active`**: Lists all active Daily and Weekly signals meeting the recency criteria, with an explicit **`Timeframe`** column. Recreated fresh on every cycle.
2.  **`Permanent Log`**: Appends new signals chronologically, including a **`Timeframe`** column. Entries are never deleted.
3.  **Self-Healing Format Upgrade**: If an existing Excel file lacks the `Timeframe` column, the bot automatically backs it up and creates a fresh workbook with the new schema.
4.  **Lock Handling Fallback**: If the Excel file is open or locked on the system, the bot writes to **`MACD_Signals_LOCKED.xlsx`** and alerts the user via Telegram to prevent data loss.

### Telegram Alerting
*   Alerts are sent **once** per fresh crossover (tracked independently per timeframe in `macd_bot_state.json`) to prevent spam.
*   The alert title is `📢 New Daily Bullish Signal Detected!_Brat`. Every Telegram message from the bot and the watchman carries `_Brat` at the end of its title line (`tag_title`; the `_` must be escaped in Markdown messages or Telegram rejects them).
*   Crossover dates and relative lookbacks are customized (e.g. "X days ago" for Daily, "X weeks ago" for Weekly).
*   Crossover date is stored in `macd_bot_state.json` as a memory filter.
*   The trigger text details the Symbol, CMP, MACD colour and Fundamentals (both live since 2026-12-31), Crossover Date, Qty, Invested, Target 1 & Final Target (with profits), Stop Loss (with risk), and a clear buying advice string.
*   **Fundamentals block (2026-12-31, live since 2026-12-31)**: information only; it never buys, sells or stops an alert. Yearly figures from Yahoo; accounts older than about 18 months are not shown. Cut-offs are judgement, not tested on returns.
    *   Sales growth: 🟢 15% or more · 🟠 5% to under 15% · 🔴 under 5%
    *   Profit growth: 🟢 15% or more · 🟠 0% to under 15%, or no profit last year but no loss now · 🔴 profit fell, or a loss
    *   ROE: 🟢 15% or more · 🟠 8% to under 15% · 🔴 under 8%, or the company owes more than it owns (debt/equity is then left out)
    *   Debt/equity: 🟢 under 0.5 · 🟠 0.5 to 1.5 · 🔴 over 1.5
    *   Interest cover: 🟢 over 4x · 🟠 2x to 4x · 🔴 under 2x
    *   Overall, checked in this order: ⚪ n/a if fewer than 3 checks have a number; 🔴 Weak if 2 or more reds; 🟢 Strong if no red and at least 4 greens (financial companies: all 3); otherwise 🟠 Mixed.
    *   Companies in NSE's "Financial Services" industry skip debt/equity and interest cover. A missing number shows ⚪ n/a.
    *   Fetched in the background, so the alert never waits. If not ready, the alert shows ⚪ and the 5-minute check shows them if they have arrived. Kept for 7 days.
    *   The link opens Screener, which first shows standalone figures (tap **View Consolidated**). Its numbers may differ from Yahoo's.
    *   **Checked on the server (2026-12-31)**: Yahoo figures read for CLEANMAX and INFY. Sales come from Yahoo's `OperatingRevenue` row when there is no `TotalRevenue` (NSE companies).
*   **Link previews (live since 2026-12-31)**: switched off in the bot's Telegram messages.

---

## 7. Interactive Order Execution & Tracking

### Broker choice, Session Caching & Authentication (broker switch added 2026-12-20)
*   **Which broker**: `BROKER` in `.env` picks it: `mstock` (default, **mStock / Mirae Asset MAPS, Type A**) or `zerodha` (kept as an option, not used). Code: `broker.py` (switch), `mstock_client.py`, `zerodha_client.py`. Both clients offer the same methods, so the bot does not care which one is active.
*   **Every mStock API detail is in `.env`** (see `.env.example`): base URL, API version header, OTP checksum, product, order variety, symbol suffix, auth mode, timeout. Defaults match the docs: https://tradingapi.miraeassetmaps.in/docs/v1/typeA/User/
*   **Session Token Caching**: Upon successful login, the active token is saved to `macd_bot_state.json` (key `broker_access_token`).
*   **Auto-Restore**: On startup or restart, the bot attempts to load the cached token and validate the session. If valid, it reconnects immediately.
*   **mStock login, three ways (`MSTOCK_AUTH_MODE`)**. **The token dies at 12:00 AM the same day, so a login is needed every trading day.**
    *   `otp`: the bot calls `connect/login` (username + password), mStock texts an OTP, you reply with it on Telegram, the bot calls `session/token`. **If TOTP is switched on in the mStock account, no SMS is sent at all** (the bot still says "OTP was sent"), so use `totp`.
    *   `totp`, no secret: type `login`, then send the 6-digit authenticator code; the bot calls `session/verifytotp`.
    *   `totp` + `MSTOCK_TOTP_SECRET` (**automatic, added 2026-12-21**): the bot makes the 6-digit code itself (`totp_now`, standard RFC 6238, SHA-1, no extra package; checked against the official test values and against `pyotp`) and logs in by itself whenever the session is missing or expired, normally at the first scan of the day. No Telegram step. If it fails it warns once a day, retries on each scan, and `login` falls back to asking for the code.
    *   **Warm-up**: before `verifytotp` the bot first calls `connect/login`, because calling `verifytotp` cold often returns a 502 (lesson from the FinFlow project). So username and password are recommended in TOTP mode too (optional: if blank, the warm-up is skipped). A failed warm-up is logged and the login is still tried.
    *   **The secret is a password**: it is the long base32 string from the TOTP set-up, not the 6-digit code. It lives only in the server `.env` (mode 600, never in GitHub), is hidden when the config is printed, and is never logged or sent to Telegram. With it plus the API key anyone can log in to the account, so a break-in on the server would also expose the account.
    *   **Weekend maintenance**: mStock is often down from Saturday evening to late Sunday night (login returns 403, 502 or 503). Do not change API keys or TOTP secrets because of that; retry on Monday.
*   **Zerodha login (only if `BROKER=zerodha`)**: the bot sends an authorize link; you paste the redirected URL back.
*   **Manual Login**: User can type `login` at any time to start a new login.
*   **Static IP**: not checked against mStock's rules. Ask mStock whether the server IP must be registered. For Zerodha it was registered in the Kite Developer portal.

### Customise Quantity
*   Each alert also has `➖ 50%`, `➕ Double` and `✏️ Custom` buttons. Custom asks you to type a number in the chat. The Buy/Sell buttons then use the new quantity. (Present in code since July; documented 2026-12-16.)

### Interactive Buy/Sell Buttons
*   Each crossover alert is sent with inline buttons: `[ 🛒 Buy {Qty} Qty ]` and `[ 🛑 Sell {Qty} Qty ]`.
*   Clicking **Buy** or **Sell** places a **Market Order** immediately on the active broker (Cash & Carry / CNC mode) to guarantee execution at prevailing prices.
*   **Broker Order Configuration**:
    *   **mStock (default)**: `POST {MSTOCK_BASE_URL}/orders/{MSTOCK_ORDER_VARIETY}` with `order_type=MARKET`, `product=MSTOCK_PRODUCT` (CNC), `validity=DAY`, `price=0`, exchange `NSE`, symbol = ticker + `MSTOCK_SYMBOL_SUFFIX` (`-EQ`, e.g. `BIOCON-EQ`, as in the mStock docs). The reply is judged by its `status` field, because mStock can answer HTTP 200 with an error. **Fix (2026-12-21):** an HTTP 200 reply that is neither `status=success` nor `status=error` with a `message` (seen live as "Auto-Sell Failed ... HTTP 200" for BSE and MON100) is now treated as UNCERTAIN: the order may have gone through, so it is not retried that day, and the Telegram message names the reply's keys and status so the real shape can be seen. Before this fix it was a plain failure and auto-sell retried it after 10 minutes.
    *   **Zerodha**: variety REGULAR, product CNC, exchange NSE, plain symbol (e.g. `BIOCON`).
*   **Price at click time**: the order is a market order, so it fills at the live price when you press Buy, not the alert price (Zerodha only: `market_protection=1.0` caps slippage at 1%; mStock has no such field, so there is **no slippage cap on mStock**). The quantity is fixed when the alert is sent (₹25,000 / alert price) unless you change it with the quantity buttons; it is not recomputed at click time. Targets and Stop Loss also stay as at alert time.
*   After successful execution, the button block on the Telegram message is edited to show `[Executed: BUY/SELL {Qty} Qty]`.

### Automated Target Profit Sell (10% gain; was ₹300 until 2026-12-29, live since 2026-12-29, commit 214b096)
*   **Active Holdings & Positions Scanning**: During every 5-minute scan cycle, the bot scans active **Holdings** (multi-day trades) and **Positions** (same-day open trades) directly from your broker account.
*   **mStock data quirks (handled in `mstock_client.py`)**: the API's own `pnl` fields come back as 0, so profit is worked out as `(last_price - average_price) x quantity` (and is 0 if either price is missing). Holdings name companies in full ("BANK OF MAHARASHTRA"), so each holding is turned into its NSE ticker through the script master (`instruments/scriptmaster`, matched on `instrument_token`); a holding that cannot be matched is skipped and logged, never guessed. Positions with a blank product are read as CNC.
*   **Check frequency**: a separate thread checks every **10 seconds** during market hours (not once per 5-minute scan).
*   **Auto-Sell Trigger (default)**: If the unrealized P&L of any trade in either holdings or positions reaches **10% of what was paid** for those shares, the bot immediately places a market sell order for the full quantity to lock in the profit. This applies to ALL holdings/positions in the broker account, not only trades the bot placed. **Decision (owner, 2026-12-16): keep it this way** - sell at the default profit whether bought via the bot or manually.
*   **Custom sell per stock (added 2026-12-16)**: send these in the Telegram chat. A stock with a custom rule does not use the default; it follows its own rule. All other stocks use the 10% default.
    *   `setsell SYMBOL 800` : sell when profit reaches ₹800
    *   `setsell SYMBOL @4200` : sell when price reaches ₹4,200
    *   `clearsell SYMBOL` : remove the rule · `sells` : list all rules
    *   Rules are saved in `macd_bot_state.json` (`custom_sell`) and removed automatically after any successful sell of that symbol.
*   **Telegram Notification**: Sends an automated alert directly to Telegram when a profit target is met and successfully sold.
*   **Manual Override**: You can still manually click `Sell` on the Telegram crossover message at any time before the 10% target is met.

### Target / Stop-Loss Alerts (alert only)
*   For positions bought through the Buy button, the bot sends a Telegram alert with a Sell button when price reaches Stop Loss, Target 1 or Final Target. It does **not** sell by itself on these. (Documented 2026-12-16.)

### Daily P&L Summary Report
*   **Automated Trigger**: Sent automatically at **3:45 PM IST** every trading day (Monday-Friday) after market close.
*   **Content**:
    *   **Booked Profits**: List of all buys and sells executed today by the bot, along with individual P&L, total realized daily P&L, and **Cumulative Realized P&L (Till Date)** tracked in the state.
    *   **New Entries**: List of all new positions entered today (quantities + invested amounts).
    *   **Portfolio Snapshot**: Real-time snapshot of active Holdings and Positions (quantities, CMP, and current unrealized P&L), including **Total Portfolio Value** and **Total Unrealized MTM P&L**.

---

## 9. Session record 2026-12-29: alert upgrades, research, next steps

**Built and deployed (commit 8ba065e)**
*   Signal, stop-loss and target alerts show the NSE industry (from the saved Nifty 500 list).
*   About 5 minutes after a daily signal alert (at the next scan) a follow-up shows: still crossed or not, MACD yesterday / at alert / now, gap over the signal line, RSI(14). Information only.

**Checked**: all 5 test files passed; code review found no blockers; after deploy the bot was online, session restored, scans completing. A TEST follow-up for NUVAMA reached Telegram. A TEST for PHOENIXLTD also arrived. The first real alert after the deploy (AEGISVOPAK, 14:38 IST) left the follow-up queue with no send error; the owner confirmed it arrived.

**Known issue (found in the live test)**: if Yahoo rate-limits the price history, the follow-up cannot be worked out and is dropped, with only a log line. Scans and orders are not affected. **Fixed and deployed (d16ff32)**: `macd_rsi` returns None under 200 days of history, so the message says "Could not get fresh data".

**Research (NSE daily data since 2015, today's Nifty 500 so survivorship bias; not intraday)**
*   MACD cross showed no reliable edge over buying uptrend days or just holding the stocks.
*   RSI below 55, 60, 65 or 70 did not improve results overall. "MACD climbing" is automatically true on the cross day.
*   Rs.300 auto-sell: about 98% wins with no stop but average near zero; negative with a 5% or 10% stop.

**Target test (same day, not independently reviewed)**: with no stop, a 10% target made about 16%/yr, Rs.300 about 0.6%, holding about 21%. See `research/us_backtest/RESULTS_TARGET.md`. Owner chose 10%; code and tests changed the same day, deployed as 214b096 the same day. Checked read-only after deploy: no holding met the new rule. Zerodha only (not used now, unverified): T1 shares could make the cost look too small and sell early; fix before ever switching broker.

**Possible features (none tested to improve returns)**: second check near 3:10 pm; % to target and stop and reward after fees; same-industry holdings count; Nifty above/below 200-day average; fix lost stop-loss alert (marked sent even if Telegram fails); compare holdings before stop/target alerts; warn when auto-sell stops working.

**Recommended order**: 1) done; 2) done, 10% auto-sell is live (stop-loss rule still open); 3) fix the lost stop-loss alert; 4) add % to target and stop; 5) review a week of follow-ups before adding more.

---

## 10. Deploy record 2026-12-31: MACD colours and company health (PR 6)

Live on the server at `d5f396d` (was `214b096`). Roll back: `git checkout 214b096` then `bash start_server.sh`.

**Tested before deploy (laptop):** all six test files pass on the merged code. Testing found that company health always showed n/a (Yahoo has no `TotalRevenue` row for NSE companies); fixed before merge, with a test.

**Tested on the live server, 2026-12-31 evening (market closed):**
*   Bot restarted and online under PM2.
*   Yahoo figures read for CLEANMAX and INFY; background fetch saved INFY to `fundamentals_cache.json` and read it back.
*   One TEST alert (made-up stock TESTSTOCK, made-up figures) accepted by Telegram.

**NOT yet proven live:**
*   A real signal alert with the colour and health lines, and its 5-minute check (needs a real cross in market hours).
*   mStock session after the restart: mStock answered HTTP 502 at 18:44 and 18:46 IST, so the bot was logged out of the broker that evening (no Buy, Sell or auto-sell until a login works). It should log in by itself from 9:00 IST on the next trading day (Fri 2027-01-01). If it does not, send `login`.

## 8. Server, watchman and safety rules (updated 2026-12-16)

*   **Where it runs**: the server only, under PM2 as `brat-equity-bot` (`bash start_server.sh`). The laptop auto-start is disabled. Never run two copies.
*   **Hold by name (2026-12-26)**: `/hold`, `/unhold`, `/holds` (slash optional) accept symbols or company names (NSE's full company list, refreshed weekly, plus the Nifty 500 list); an ambiguous name changes nothing and lists the choices.
*   **No ETF auto-sell (2026-12-26)**: auto-sell only sells company shares. Holdings: ISIN starting INF or IN0 is skipped. No ISIN (positions): checked against NSE's ETF list (`nse_etf_list.csv`, daily); list unknown = not sold.
*   **Daily login (2026-12-26)**: `daily_login_if_due` logs in on each trading day (market calendar, including openday) from 9:00 IST; on holidays the owner taps Login (automatic TOTP only), once a day, retry every 10 minutes if it fails, one failure warning a day.
*   **Market calendar (2026-12-26)**: `market_calendar.py` holds NSE holidays for 2026 and 2027 (from nseindia.com) and decides open/closed for scans, auto-sell, daily summary and watchman. Telegram: `openday`, `closeday`, `resetday`, `days`; saved in `market_days.json` (not in git). Add 2028 when published (bot warns). Known limit: the watchman cron runs Monday to Friday only, so a weekend special session is not watched.
*   **Watchman**: `watchdog.py` from cron every 10 minutes. It reads `heartbeat.txt`, written only after a scan that got data for at least 80% of stocks. Warns on Telegram after 20 quiet minutes (from 25 minutes after the open to the close, trading days only); sends "health OK" once a day. It cannot warn if the whole server is off.
*   **Sold-today fix (2026-12-21)**: a holding sold earlier the same day stays in the holdings list until settlement and shows as a negative CNC position. The bot used to try to sell it again (mStock: "SCRIP LIMIT INSUFFICIENT ... AVAILABLE QTY IS - 0" for BSE and MON100, rejected every 10 minutes). Auto-sell now reads positions first and only sells holding quantity minus today's sold quantity; profit is scaled to that quantity.
*   **Rejection cap (2026-12-21)**: a clearly rejected auto-sell is retried after 10 minutes, but at most `MAX_SELL_REJECTS` = 2 tries per stock per day (e.g. unsettled shares mStock will not sell). The 2nd alert says "giving up for today". Counted in memory, so a restart resets it.
*   **Daily Summary sold-today fix (2026-12-21)**: the Active Portfolio Snapshot takes shares sold today off the holdings list (same `sold_today_qty()` guard as auto-sell). If a stock comes in more than one holdings row, the sold shares are taken off the rows in order. Profit is scaled to the shares left.
*   **Auto-sell alert headlines (2026-12-21)**: `✅ Auto-Sell SENT: X` (order accepted, check fill) · `❌ Auto-Sell NOT done: X` (clear rejection: reason, nothing sold, retry in 10 min) · `⚠️ Auto-Sell UNCLEAR: X` (may have gone through, no retry today). Built in `autosell_failed_text()`.
*   **Order result check (2026-12-26)**: mStock order replies arrive wrapped in a one-item list; the client now reads them (before, every order showed as failed/UNCLEAR). After an accepted order the bot reads the order book (`check_order()`, 4 tries) and reports BOUGHT / SOLD / DONE, the rejection reason, part fills, or NOT CONFIRMED. Unconfirmed sales add no profit. Not yet seen on a live order.
*   **Repeat-tap guard (2026-12-26)**: a second Buy/Sell tap for the same stock is ignored for 60 s, or 10 min when the first order's result is unknown (also blocks a Sell tap while an auto-sell is unconfirmed). Held in memory only.
*   **Trade diary and report (2026-12-26)**: `trade_diary.py` appends one CSV line per alert and per order (done / not_confirmed / refused / unclear). Weekly score and a self-contained HTML report go to Telegram (Friday after 3:45 PM IST, `score`, or the menu button). Booked profit counts only confirmed sales with a known buy price, before charges. Record-only: a write failure never stops an order. No web server.
*   **Hold (2026-12-26)**: `hold SYM [SYM ...]` / `unhold` / `holds`. Saved in the state file (`held`), survives sells and restarts; checked in `autosell_blocked()`, so it beats every sell rule. Manual Buy/Sell and target/SL alerts are unaffected.
*   **Auto-sell safety**: one accepted order per stock per day (cleared by a new Buy through the bot); 10-minute wait after a rejection; positions only if CNC and NSE; the message says the order was sent, not filled.
*   **State file**: written atomically under one lock; a scan merges only its own keys, so Telegram commands typed mid-scan are kept.
*   **Broker session**: a network error no longer logs the bot out; only an expired token does. mStock is checked with `user/fundsummary` (read-only).
*   **Static IP**: brokers may require the server's IP to be whitelisted before the API can place orders (Zerodha Kite: developer profile, IP whitelist). For mStock this is **unconfirmed**.
*   **mStock not yet proven live (2026-12-20)**: built from the docs and tested against a pretend API only. Unverified: whether orders want `INFY-EQ` or `INFY` (change `MSTOCK_SYMBOL_SUFFIX`), what `used_quantity` means on a holding, and whether pledged shares can be sold. Do the first real order small.
*   **Read-only live check (added 2026-12-21)**: `python mstock_check.py` on the server logs in, reads holdings, positions and the fund summary, and says PASS / FAIL / MISSING for each field the bot relies on. It places no orders and prints no secrets. Run it before the first real order and after any mStock change. Another project (FinFlow) fetches holdings from the *Type B* API with different field names, so Type A holdings are the first thing this check should confirm.
*   **WARNING: auto-sell touches EVERY holding in the account.** Before using an mStock account with this bot, confirm it is the account meant for it. Long-term holdings, or holdings that belong to someone else, would be sold automatically once they are up 10%. If the account holds anything that must not be sold, change the auto-sell rule first (it is a small change: limit it to stocks bought through the bot).
*   **Other known gaps**: only the plain NSE series tags (`-EQ`, `-BE`, `-XT`, `-RR`, `-BL`, `-BZ`) are stripped from symbols, and a sell always goes out as `<ticker><suffix>`, so a position held in a non-EQ series may be refused. Right after midnight the 10-second auto-sell loop logs an auth error until the first scan of the day logs in again. A stray number sent while logged in is ignored, not treated as a code.
