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
*   The alert title explicitly states if it's a **Daily** or **Weekly** crossover (e.g. `📢 New MACD Weekly Bullish Crossover Detected!`).
*   Crossover dates and relative lookbacks are customized (e.g. "X days ago" for Daily, "X weeks ago" for Weekly).
*   Crossover date is stored in `macd_bot_state.json` as a memory filter.
*   The trigger text details the Symbol, CMP, Crossover Date, Qty, Invested, Target 1 & Final Target (with profits), Stop Loss (with risk), and a clear buying advice string.

---

## 7. Interactive Order Execution & Tracking

### Session Caching & Zerodha Authentication
*   **Session Token Caching**: Upon successful login, the active token is saved to `macd_bot_state.json`.
*   **Auto-Restore**: On startup or restart, the bot attempts to load the cached token and validate the session. If valid, it reconnects immediately.
*   **Interactive Login link**: If the session has expired or is invalid, the bot sends a link to Telegram: `🔗 [Authorize Zerodha]`.
*   **Manual Login**: User can type `login` at any time to force a new link request.
*   **Interactive Prompts**: Once the user authorizes the login, they copy and paste the redirected URL (e.g., `https://127.0.0.1:8000/?status=success&request_token=XXXXXX`) into the Telegram bot chat. The bot automatically extracts the token and connects to Zerodha.
*   **Allowed IPs whitelisting**: Orders are whitelisted by registering both the public IPv4 and IPv6 addresses on separate lines in the Kite Developer portal settings.

### Customise Quantity
*   Each alert also has `➖ 50%`, `➕ Double` and `✏️ Custom` buttons. Custom asks you to type a number in the chat. The Buy/Sell buttons then use the new quantity. (Present in code since July; documented 2026-12-16.)

### Interactive Buy/Sell Buttons
*   Each crossover alert is sent with inline buttons: `[ 🛒 Buy {Qty} Qty ]` and `[ 🛑 Sell {Qty} Qty ]`.
*   Clicking **Buy** or **Sell** places a **Market Order** immediately on Zerodha (Cash & Carry / CNC mode) to guarantee execution at prevailing prices.
*   **Verified Broker Order Configuration**:
    *   **Variety**: `"REGULAR"`
    *   **Product Type**: `"CNC"`
    *   **Exchange**: `"NSE"`
    *   **Trading Symbol**: Standard symbols (e.g. `BIOCON`) without any broker-specific suffixes.
*   **Price at click time**: the order is a market order, so it fills at the live price when you press Buy, not the alert price (`market_protection=1.0` caps slippage at 1%). The quantity is fixed when the alert is sent (₹25,000 / alert price) unless you change it with the quantity buttons; it is not recomputed at click time. Targets and Stop Loss also stay as at alert time.
*   After successful execution, the button block on the Telegram message is edited to show `[Executed: BUY/SELL {Qty} Qty]`.

### Automated Target Profit Sell (₹300 Target)
*   **Active Holdings & Positions Scanning**: During every 5-minute scan cycle, the bot scans active **Holdings** (multi-day trades) and **Positions** (same-day open trades) directly from your Zerodha account.
*   **Check frequency**: a separate thread checks every **10 seconds** during market hours (not once per 5-minute scan).
*   **Auto-Sell Trigger (default)**: If the unrealized P&L of any trade in either holdings or positions touches or exceeds **₹300**, the bot immediately places a market sell order for the full quantity to lock in the profit. This applies to ALL Zerodha holdings/positions, not only trades the bot placed. **Decision (Bharat, 2026-12-16): keep it this way** - sell at the default profit whether bought via the bot or manually.
*   **Custom sell per stock (added 2026-12-16)**: send these in the Telegram chat. A stock with a custom rule is NOT sold at ₹300; it follows its own rule. All other stocks keep the ₹300 default.
    *   `setsell SYMBOL 800` : sell when profit reaches ₹800
    *   `setsell SYMBOL @4200` : sell when price reaches ₹4,200
    *   `clearsell SYMBOL` : remove the rule · `sells` : list all rules
    *   Rules are saved in `macd_bot_state.json` (`custom_sell`) and removed automatically after any successful sell of that symbol.
*   **Telegram Notification**: Sends an automated alert directly to Telegram when a profit target is met and successfully sold.
*   **Manual Override**: You can still manually click `Sell` on the Telegram crossover message at any time before the ₹300 target is met.

### Target / Stop-Loss Alerts (alert only)
*   For positions bought through the Buy button, the bot sends a Telegram alert with a Sell button when price reaches Stop Loss, Target 1 or Final Target. It does **not** sell by itself on these. (Documented 2026-12-16.)

### Daily P&L Summary Report
*   **Automated Trigger**: Sent automatically at **3:45 PM IST** every trading day (Monday-Friday) after market close.
*   **Content**:
    *   **Booked Profits**: List of all buys and sells executed today by the bot, along with individual P&L, total realized daily P&L, and **Cumulative Realized P&L (Till Date)** tracked in the state.
    *   **New Entries**: List of all new positions entered today (quantities + invested amounts).
    *   **Portfolio Snapshot**: Real-time snapshot of active Holdings and Positions (quantities, CMP, and current unrealized P&L), including **Total Portfolio Value** and **Total Unrealized MTM P&L**.

---

## 8. Auto-start and Server Move (added 2026-12-16)

*   **Auto-start (this laptop)**: Windows Task Scheduler task `BratEquity-MACD-Bot` runs `LAUNCH_MACD_BOT.bat` at logon and weekdays 11:35 local (Singapore time) = 9:05 AM IST; it may wake the laptop. To turn off: Task Scheduler, right-click the task, Disable.
*   **Before moving to the VPS**: (1) Disable the laptop task, or two bots will alert and auto-sell twice. (2) The server already runs a separate Fortress MACD bot (`/opt/macd-bot`); use a different folder and do not overwrite it. (3) Both use single-instance port 48261, so change the port in this copy. (4) Use a separate Telegram bot token if Fortress uses the same one. (5) Add the server's IP in the Kite portal. (6) The `.bat` file is Windows only; on Linux use PM2 or systemd.
