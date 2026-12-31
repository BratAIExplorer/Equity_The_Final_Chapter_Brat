import os
import sys
import time
import json
import logging
import io
import re
import functools
import datetime
import pytz
import requests
import pandas as pd
import numpy as np
from openpyxl import load_workbook
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from dotenv import load_dotenv
import threading
from broker import make_broker
import market_calendar
import trade_diary
import fundamentals

# Global Broker variables
broker_client = None

# Define IST timezone
IST = pytz.timezone('Asia/Kolkata')

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.FileHandler("macd_bot.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("MACDBot")

class RedactToken(logging.Filter):
    """requests errors include the /bot<TOKEN>/ URL; blank it before it is written."""
    def filter(self, record):
        record.msg = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot<redacted>", record.getMessage())
        record.args = ()
        return True

for _handler in logging.getLogger().handlers:
    _handler.addFilter(RedactToken())

os.umask(0o077)  # state file holds the broker token

# One lock for every read-change-write of the state file (scan, buttons and auto-sell are separate threads)
STATE_LOCK = threading.RLock()

# File Paths
STATE_FILE = "macd_bot_state.json"
HEARTBEAT_FILE = "heartbeat.txt"   # touched only after a scan that really got data
EXCEL_FILE = "MACD_Signals.xlsx"
CACHE_FILE = "nifty500_cache.csv"
ETF_CACHE_FILE = "nse_etf_list.csv"
NAMES_CACHE_FILE = "nse_equity_list.csv"     # every NSE company, so /hold works by name
NAMES_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
ETF_LIST_URL = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"

# Alert only if the MACD cross happened this many trading days ago or less.
# 0 = today only. 1 = today or yesterday.
MAX_DAYS_SINCE_CROSS = 1

# Launch date: crosses dated before this are never posted.
SIGNALS_FROM_DATE = "2026-12-16"

# Daily chart only. Set True to bring back the weekly scan.
ENABLE_WEEKLY_SCAN = False

# Default auto-sell: sell when a holding/position is up this much.
DEFAULT_SELL_PERCENT = 10.0    # default auto-sell: gain on what was paid for the shares

# Alert colour only (never a buy/sell rule): green when MACD is above its signal line by this % of the price.
MACD_GREEN_GAP_PERCENT = 0.10

# Load environment variables
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")

if not TELEGRAM_BOT_TOKEN or not TELEGRAM_ADMIN_ID:
    logger.error("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_ADMIN_ID in .env file!")
    sys.exit(1)

# Helper: Format Rupees
def format_rs(val):
    if pd.isna(val) or val is None:
        return "N/A"
    return f"₹{val:,.2f}"

# Helper: Format Percentage
def format_pct(val):
    if pd.isna(val) or val is None:
        return "0.00%"
    return f"{val:+.2f}%"

# Send Telegram Message
def tag_title(text):
    """Put _Brat at the end of the first line. Escaped, because a bare _ breaks Telegram Markdown."""
    head, sep, rest = text.partition("\n")
    return f"{head}\\_Brat{sep}{rest}"

def send_telegram_message(text, reply_markup=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_ADMIN_ID,
        "text": tag_title(text),
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code != 200:
            logger.error(f"Failed to send Telegram message: {r.text}")
            return False
        return True
    except Exception as e:
        logger.error(f"Error sending Telegram message: {e}")
        return False

# Load State File
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Error loading state file: {e}")
    return {"alerted_crossovers": {}}

def _locked(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with STATE_LOCK:
            return func(*args, **kwargs)
    return wrapper

# Save State File
def save_state(state):
    try:
        with STATE_LOCK:
            with open(STATE_FILE + ".tmp", "w") as f:
                json.dump(state, f, indent=4)
            os.replace(STATE_FILE + ".tmp", STATE_FILE)   # never leaves a half-written file
    except Exception as e:
        logger.error(f"Error saving state file: {e}")

# Fetch Nifty 500 Stock List
def get_nifty500_symbols():
    """
    Downloads Nifty 500 symbol list from NSE India.
    Falls back to cached CSV, and then to a default hardcoded list if all fail.
    """
    url = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    logger.info("Fetching Nifty 500 stock list from NSE...")
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code == 200:
            df = pd.read_csv(io.StringIO(r.text))
            if 'Symbol' in df.columns:
                symbols = df['Symbol'].dropna().unique().tolist()
                # Save to cache
                df.to_csv(CACHE_FILE, index=False)
                logger.info(f"Successfully loaded {len(symbols)} symbols from NSE and cached them.")
                return symbols
    except Exception as e:
        logger.warning(f"Failed to fetch Nifty 500 from NSE: {e}. Trying cached file.")
        
    # Check cache
    if os.path.exists(CACHE_FILE):
        try:
            df = pd.read_csv(CACHE_FILE)
            if 'Symbol' in df.columns:
                symbols = df['Symbol'].dropna().unique().tolist()
                logger.info(f"Successfully loaded {len(symbols)} symbols from local cache.")
                return symbols
        except Exception as e:
            logger.error(f"Failed to load Nifty 500 from cache: {e}")
            
    # Fallback to hardcoded list if both fail
    logger.warning("Using hardcoded fallback list of top Nifty stocks.")
    return [
        "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "HINDUNILVR", "ITC", "SBIN", "BHARTIARTL", "KOTAKBANK",
        "LT", "AXISBANK", "HCLTECH", "ASIANPAINT", "MARUTI", "SUNPHARMA", "TITAN", "BAJFINANCE", "ULTRACEMCO", "NTPC",
        "TATAMOTORS", "POWERGRID", "JSWSTEEL", "ADANIENT", "M&M", "COALINDIA", "WIPRO", "BAJAJFINSV", "NESTLEIND", "TATASTEEL",
        "IOC", "GRASIM", "TECHM", "BRITANNIA", "ADANIPORTS", "HINDALCO", "DRREDDY", "CIPLA", "TATACONSUM", "APOLLOHOSP",
        "EICHERMOT", "DIVISLAB", "BAJAJ-AUTO", "INDUSINDBK", "BPCL", "UPL", "HEROMOTOCO", "DABUR", "PIDILITIND", "GODREJCP"
    ]

def industry_line(symbol):
    """'● *Industry*: ...' from the saved Nifty 500 list; empty if the stock is not in it."""
    try:
        df = pd.read_csv(CACHE_FILE)
        name = df.loc[df["Symbol"] == symbol, "Industry"].dropna()
        return f"● *Industry*: {name.iloc[0]}\n" if len(name) else ""
    except Exception as e:      # an alert must still go out without it
        logger.debug(f"No industry for {symbol}: {e}")
        return ""

def macd_tick(gap, price, crossed="Crossed over"):
    """Red / amber / green words for the MACD cross. gap = MACD minus its signal line."""
    if gap <= 0:
        return "🔴 Crossed back: MACD is now below its signal line"
    percent = gap / price * 100
    colour, strength = ("🟢", "strong") if percent >= MACD_GREEN_GAP_PERCENT else ("🟠", "weak")
    return f"{colour} {crossed}, {strength} (gap is {percent:.3f}% of price, green needs {MACD_GREEN_GAP_PERCENT:.2f}%)"

# Fetch Live LTP (CMP) using Yahoo Finance Chart API (Single Ticker)
def fetch_live_ltp(symbol):
    """
    Fetches the live LTP (Last Traded Price) from Yahoo Finance chart API.
    Returns tuple of (symbol, ltp) or (symbol, None) if failed.
    """
    yf_symbol = f"{symbol}.NS"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_symbol}?interval=1m&range=1d"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://finance.yahoo.com/"
    }
    try:
        r = requests.get(url, headers=headers, timeout=10)
        if r.status_code == 200:
            data = r.json()
            meta = data.get("chart", {}).get("result", [{}])[0].get("meta", {})
            ltp = meta.get("regularMarketPrice")
            if ltp:
                return symbol, float(ltp)
    except Exception as e:
        logger.debug(f"Failed to fetch live LTP for {symbol}: {e}")
    return symbol, None

# Fetch Live LTP in Parallel
def fetch_all_live_prices(symbols):
    logger.info(f"Fetching live LTP for {len(symbols)} symbols in parallel...")
    prices = {}
    with ThreadPoolExecutor(max_workers=30) as executor:
        futures = {executor.submit(fetch_live_ltp, sym): sym for sym in symbols}
        for future in as_completed(futures):
            sym, ltp = future.result()
            if ltp is not None:
                prices[sym] = ltp
    logger.info(f"Successfully fetched live LTP for {len(prices)}/{len(symbols)} symbols.")
    return prices

# Download Historical Daily Candles in Chunks
def download_historical_data(symbols):
    """
    Downloads 1 year of daily historical Close price series for the symbols in chunks.
    Returns a dictionary of symbol -> pandas Series of Close prices.
    """
    import yfinance as yf
    
    chunk_size = 100
    all_series = {}
    
    logger.info(f"Downloading historical daily data for {len(symbols)} symbols in chunks of {chunk_size}...")
    
    for i in range(0, len(symbols), chunk_size):
        chunk = symbols[i : i + chunk_size]
        yf_symbols = [f"{sym}.NS" for sym in chunk]
        
        try:
            # Download Close prices only to save bandwidth and speed up
            data = yf.download(
                tickers=yf_symbols,
                period="1y",
                interval="1d",
                group_by="ticker",
                progress=False
            )
            
            # Extract the Close series for each symbol in chunk
            for sym in chunk:
                yf_sym = f"{sym}.NS"
                if yf_sym in data.columns.levels[0] if isinstance(data.columns, pd.MultiIndex) else yf_sym == data.name if isinstance(data, pd.Series) else False:
                    # MultiIndex columns case
                    close_series = data[yf_sym]['Close']
                    if not close_series.empty:
                        all_series[sym] = close_series
                elif yf_sym in data.columns:
                    # Flat columns case
                    close_series = data[yf_sym]
                    if not close_series.empty:
                        all_series[sym] = close_series
                        
        except Exception as e:
            logger.error(f"Error downloading chunk {i//chunk_size + 1}: {e}")
        
        time.sleep(0.5) # small delay to avoid rate limiting
        
    logger.info(f"Successfully downloaded history for {len(all_series)}/{len(symbols)} symbols.")
    return all_series

# Download Historical Weekly Candles in Chunks
def download_historical_weekly_data(symbols):
    """
    Downloads 5 years of weekly historical Close price series for the symbols in chunks.
    Returns a dictionary of symbol -> pandas Series of Close prices.
    """
    import yfinance as yf
    
    chunk_size = 100
    all_series = {}
    
    logger.info(f"Downloading historical weekly data for {len(symbols)} symbols in chunks of {chunk_size}...")
    
    for i in range(0, len(symbols), chunk_size):
        chunk = symbols[i : i + chunk_size]
        yf_symbols = [f"{sym}.NS" for sym in chunk]
        
        try:
            data = yf.download(
                tickers=yf_symbols,
                period="5y",
                interval="1wk",
                group_by="ticker",
                progress=False
            )
            
            # Extract the Close series for each symbol in chunk
            for sym in chunk:
                yf_sym = f"{sym}.NS"
                if yf_sym in data.columns.levels[0] if isinstance(data.columns, pd.MultiIndex) else yf_sym == data.name if isinstance(data, pd.Series) else False:
                    close_series = data[yf_sym]['Close']
                    if not close_series.empty:
                        all_series[sym] = close_series
                elif yf_sym in data.columns:
                    close_series = data[yf_sym]
                    if not close_series.empty:
                        all_series[sym] = close_series
                        
        except Exception as e:
            logger.error(f"Error downloading weekly chunk {i//chunk_size + 1}: {e}")
        
        time.sleep(0.5) # small delay to avoid rate limiting
        
    logger.info(f"Successfully downloaded weekly history for {len(all_series)}/{len(symbols)} symbols.")
    return all_series

# Calculate indicators, targets, SL and Position Sizing
def analyze_stock(symbol, close_series, ltp, timeframe="daily"):
    """
    Appends today's live LTP as the latest candle, calculates MACD & EMAs,
    checks for crossovers and drops, and computes targets, SL, and risk/reward.
    """
    # Ensure close_series is a pandas Series (squeeze if it is a DataFrame)
    if isinstance(close_series, pd.DataFrame):
        close_series = close_series.squeeze()
        
    # Make a copy of close_series and convert index to datetime without timezone
    close_series = close_series.copy()
    close_series.index = pd.to_datetime(close_series.index).tz_localize(None)
    
    if close_series.empty:
        return None

    if timeframe == "daily":
        # Get the latest date in the index BEFORE calling dropna()
        latest_date_in_db = close_series.index[-1].date()
        
        # Get today's date in IST
        today_ist = datetime.datetime.now(IST).date()
        
        # If today is a trading day and the market has opened, the latest trading day is today.
        # Otherwise (weekend, holiday, before open), it is the latest date that yfinance returned.
        hours = market_calendar.session(today_ist)
        if hours and datetime.datetime.now(IST).time() >= hours[0]:
            target_date = today_ist
        else:
            target_date = latest_date_in_db
    else:  # timeframe == "weekly"
        today_ist = datetime.datetime.now(IST).date()
        # Monday of the current week
        monday_of_current_week = today_ist - datetime.timedelta(days=today_ist.weekday())
        
        # Check if we are past Monday 9:15 AM IST
        now_ist_time = datetime.datetime.now(IST).time()
        is_after_monday_open = True
        if today_ist.weekday() == 0:  # If today is Monday
            is_after_monday_open = now_ist_time >= datetime.time(9, 15)
        elif today_ist.weekday() > 0: # Tuesday-Sunday
            is_after_monday_open = True
        else:
            is_after_monday_open = False
            
        if is_after_monday_open:
            target_date = monday_of_current_week
        else:
            target_date = monday_of_current_week - datetime.timedelta(days=7)
            
    target_dt = pd.to_datetime(target_date)
    
    # Update or append the target date with the live LTP
    close_series[target_dt] = ltp
    
    # Clean the close series (drop any duplicate date index or other NaNs)
    close_series = close_series.dropna()
    close_series = close_series[~close_series.index.duplicated(keep='last')]
    close_series = close_series.sort_index()
    
    if len(close_series) < 200:
        # We need at least 200 days of history for 200 EMA
        return None
        
    # 3. Calculate MACD (12, 26, 9)
    ema12 = close_series.ewm(span=12, adjust=False).mean()
    ema26 = close_series.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    
    # 4. Calculate EMAs (9, 20, 50, 100, 150, 200)
    ema9 = close_series.ewm(span=9, adjust=False).mean().iloc[-1]
    ema20 = close_series.ewm(span=20, adjust=False).mean().iloc[-1]
    ema50 = close_series.ewm(span=50, adjust=False).mean().iloc[-1]
    ema100 = close_series.ewm(span=100, adjust=False).mean().iloc[-1]
    ema150 = close_series.ewm(span=150, adjust=False).mean().iloc[-1]
    ema200 = close_series.ewm(span=200, adjust=False).mean().iloc[-1]
    
    # 5. Check Bullish Crossover & Recency (strictly 0 or 1 trading candles ago)
    macd_vals = macd_line.tolist()
    sig_vals = signal_line.tolist()
    dates = close_series.index.tolist()
    
    # Check latest crossover (index -1)
    crossover_today = (macd_vals[-1] > sig_vals[-1]) and (macd_vals[-2] <= sig_vals[-2])

    # Check previous crossover (index -2)
    crossover_yesterday = (macd_vals[-2] > sig_vals[-2]) and (macd_vals[-3] <= sig_vals[-3])
    
    # Current trend must be bullish (MACD above Signal today)
    is_bullish_today = macd_vals[-1] > sig_vals[-1]
    
    if not is_bullish_today:
        # Bearish: Drop immediately
        return {"action": "drop"}
        
    crossover_date = None
    days_since = None
    
    if crossover_today:
        crossover_date = dates[-1].strftime('%Y-%m-%d')
        days_since = 0
    elif crossover_yesterday and MAX_DAYS_SINCE_CROSS >= 1:
        crossover_date = dates[-2].strftime('%Y-%m-%d')
        days_since = 1
    else:
        # Older than MAX_DAYS_SINCE_CROSS
        return None

    if crossover_date < SIGNALS_FROM_DATE:
        return None
        
    # Trend Filter: Ensure stock is in a primary uptrend (Price > 200 EMA and 50 EMA > 200 EMA)
    if ltp <= ema200 or ema50 <= ema200:
        return None
        
    # 6. Position Sizing
    capital = 25000
    qty = int(np.floor(capital / ltp))
    if qty <= 0:
        return None # Stock too expensive for 25k capital
    invested = qty * ltp
    
    # 7. EMA Targets & SL Calculations
    emas = {
        "EMA 20": float(ema20),
        "EMA 50": float(ema50),
        "EMA 100": float(ema100),
        "EMA 150": float(ema150),
        "EMA 200": float(ema200)
    }
    
    # Any EMA above CMP is a target candidate
    targets = {k: v for k, v in emas.items() if v > ltp}
    # Any EMA below CMP is a SL candidate
    supports = {k: v for k, v in emas.items() if v < ltp}
    
    # Determine First Target (nearest above CMP)
    if targets:
        first_target_ema_key = min(targets, key=targets.get)
        first_target_price = round(targets[first_target_ema_key], 2)
        first_target_ema = f"Weekly {first_target_ema_key}" if timeframe == "weekly" else first_target_ema_key
    else:
        first_target_ema = "5% Default (Blue Sky)"
        first_target_price = round(ltp * 1.05, 2)
        
    # Determine Final Target (topmost above CMP)
    if targets:
        final_target_ema_key = max(targets, key=targets.get)
        final_target_price = round(targets[final_target_ema_key], 2)
        final_target_ema = f"Weekly {final_target_ema_key}" if timeframe == "weekly" else final_target_ema_key
    else:
        final_target_ema = "15% Default (Blue Sky)"
        final_target_price = round(ltp * 1.15, 2)
        
    # Determine Stop Loss (nearest below CMP)
    if supports:
        sl_ema_key = max(supports, key=supports.get)
        sl_price = round(supports[sl_ema_key], 2)
        sl_ema = f"Weekly {sl_ema_key}" if timeframe == "weekly" else sl_ema_key
    else:
        sl_ema = "5% Default (SL)"
        sl_price = round(ltp * 0.95, 2)
        
    # Financial metrics
    profit_t1 = (first_target_price - ltp) * qty
    profit_final = (final_target_price - ltp) * qty
    risk_amount = (ltp - sl_price) * qty
    
    return {
        "action": "active",
        "data": {
            "Timeframe": "Daily" if timeframe == "daily" else "Weekly",
            "Symbol": symbol,
            "CMP": round(ltp, 2),
            "MACD Gap": macd_vals[-1] - sig_vals[-1],
            "Crossover Date": crossover_date,
            "Days Since Crossover": days_since,
            "Quantity": qty,
            "Invested Amount": round(invested, 2),
            "First Target Price": first_target_price,
            "First Target EMA": first_target_ema,
            "Profit T1": round(profit_t1, 2),
            "Final Target Price": final_target_price,
            "Final Target EMA": final_target_ema,
            "Profit Final": round(profit_final, 2),
            "Stop Loss Price": sl_price,
            "Stop Loss EMA": sl_ema,
            "Risk Amount": round(risk_amount, 2)
        }
    }

# --- Follow-up: about 5 minutes after a signal alert, report MACD and RSI again. Information only.
RECHECK_AFTER_SECONDS = 240     # the next scan starts 300s after the last one ends

def macd_rsi(close_series, ltp):
    """MACD, signal line, RSI(14) with today's candle at the live price, plus yesterday's MACD."""
    c = close_series.copy()
    c.index = pd.to_datetime(c.index).tz_localize(None)
    c[pd.Timestamp(datetime.datetime.now(IST).date())] = ltp
    c = c.dropna()
    c = c[~c.index.duplicated(keep='last')].sort_index()
    if len(c) < 200:      # Yahoo refused the history (rate limit): no honest numbers
        return None
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal = macd.ewm(span=9, adjust=False).mean()
    move = c.diff()
    up = move.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]     # Wilder, as TradingView
    down = (-move).clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]
    return {"price": float(ltp), "macd": float(macd.iloc[-1]), "signal": float(signal.iloc[-1]), "prev_macd": float(macd.iloc[-2]),
            "rsi": float(100 * up / (up + down)) if up + down else 50.0}

def recheck_text(symbol, then, now):
    if now is None:
        return f"🔁 *5-minute check: {symbol}*\n\nCould not get fresh data. Check the chart yourself."
    gap, old_gap = now["macd"] - now["signal"], then["macd"] - then["signal"]
    cross = macd_tick(gap, now["price"], "Still crossed")
    move = "rising" if now["macd"] > then["macd"] else "falling" if now["macd"] < then["macd"] else "flat"
    return (
        f"🔁 *5-minute check: {symbol}*\n\n"
        f"● *Cross*: {cross}\n"
        f"● *MACD*: {now['prev_macd']:.2f} yesterday, {then['macd']:.2f} at alert, {now['macd']:.2f} now ({move})\n"
        f"● *Gap over signal*: {old_gap:+.2f} at alert, {gap:+.2f} now\n"
        f"● *RSI*: {then['rsi']:.1f} at alert, {now['rsi']:.1f} now\n\n"
        f"For information only. The day's candle is not closed, so this can still change."
    )

def fundamentals_block(symbol, numbers):
    return fundamentals.block(symbol, numbers, lender="Financial Services" in industry_line(symbol))

def queue_recheck(symbol, close_series, ltp, show_fundamentals=False):
    try:
        values = macd_rsi(close_series, ltp)
        if values is None:
            logger.warning(f"No follow-up for {symbol}: not enough price history.")
            return
        with STATE_LOCK:
            state = load_state()
            state.setdefault("recheck", {})[symbol] = dict(values, at=datetime.datetime.now(IST).isoformat(),
                                                             show_fundamentals=show_fundamentals)
            save_state(state)
    except Exception as e:      # the follow-up must never stop a scan
        logger.error(f"Could not queue follow-up for {symbol}: {e}")

def send_rechecks(live_prices, historical_data):
    now = datetime.datetime.now(IST)
    for symbol, then in list(load_state().get("recheck", {}).items()):
        try:
            at = datetime.datetime.fromisoformat(then["at"])
            if at.date() == now.date():
                if (now - at).total_seconds() < RECHECK_AFTER_SECONDS:
                    continue
                series, ltp = historical_data.get(symbol), live_prices.get(symbol)
                fresh = macd_rsi(series, ltp) if series is not None and ltp else None
                text = recheck_text(symbol, then, fresh)
                if then.get("show_fundamentals"):       # they were not ready when the alert went out
                    text += "\n\n" + fundamentals_block(symbol, fundamentals.cached(symbol))
                if not send_telegram_message(text):
                    continue    # try again next scan
        except Exception as e:
            logger.error(f"Follow-up failed for {symbol}: {e}")
        with STATE_LOCK:        # sent, out of date, or broken: forget it
            state = load_state()
            state.get("recheck", {}).pop(symbol, None)
            save_state(state)

# Update Excel Workbook
def update_excel_sheets(active_list, new_crossovers):
    """
    Writes active signals to 'Currently Active' sheet (overwriting).
    Appends new crossovers to 'Permanent Log' sheet (safely).
    """
    active_df = pd.DataFrame([item for item in active_list])
    
    # We will try to write to EXCEL_FILE. If permission is denied, we will write to EXCEL_FILE_LOCKED.xlsx
    # and send a warning.
    target_file = EXCEL_FILE
    use_fallback = False
    
    # Check if we can write to the file
    if os.path.exists(EXCEL_FILE):
        try:
            # Attempt to open the file in write mode to see if it is locked
            with open(EXCEL_FILE, 'a'):
                pass
        except OSError:
            # File is locked!
            target_file = "MACD_Signals_LOCKED.xlsx"
            use_fallback = True
            logger.warning(f"Excel file {EXCEL_FILE} is locked. Writing to {target_file} instead.")
            send_telegram_message("⚠️ *Warning*: Excel file `MACD_Signals.xlsx` is open or locked. Latest signals saved to `MACD_Signals_LOCKED.xlsx` instead. Please close `MACD_Signals.xlsx` to resume standard logging.")

    # Self-Healing Format Upgrade: Check if existing file lacks "Timeframe" column
    if os.path.exists(target_file):
        need_recreate = False
        try:
            import gc
            book = load_workbook(target_file, read_only=True)
            if 'Permanent Log' in book.sheetnames:
                sheet = book['Permanent Log']
                headers = []
                for row in sheet.iter_rows(max_row=1, values_only=True):
                    headers = list(row)
                    break
                if "Timeframe" not in headers:
                    need_recreate = True
            book.close()
            del book
            gc.collect()
        except Exception as e:
            logger.error(f"Error checking column structure of {target_file}: {e}")
            
        if need_recreate:
            logger.info("Excel workbook has old schema (missing Timeframe column). Migrating...")
            backup_file = target_file.replace(".xlsx", f"_backup_{int(time.time())}.xlsx")
            try:
                time.sleep(0.2)
                os.rename(target_file, backup_file)
                logger.info(f"Backed up old Excel workbook to {backup_file}")
            except Exception as ex:
                logger.error(f"Failed to backup old Excel file {target_file}: {ex}")

    # Columns definitions
    active_cols = [
        "Timeframe", "Symbol", "CMP", "Crossover Date", "Days Since Crossover",
        "Quantity", "Invested Amount", "First Target Price", "First Target EMA",
        "Final Target Price", "Final Target EMA", "Stop Loss Price", "Stop Loss EMA", "Risk Amount"
    ]
    log_columns = [
        "Timestamp", "Timeframe", "Symbol", "CMP", "Crossover Date", "Days Since Crossover",
        "Quantity", "Invested Amount", "First Target Price", "First Target EMA",
        "Final Target Price", "Final Target EMA", "Stop Loss Price", "Stop Loss EMA", "Risk Amount"
    ]

    # 1. Handle Entire Workbook creation if not exists
    if not os.path.exists(target_file):
        try:
            with pd.ExcelWriter(target_file, engine='openpyxl') as writer:
                if not active_df.empty:
                    # ensure all columns exist
                    for c in active_cols:
                        if c not in active_df.columns:
                            active_df[c] = None
                    active_df[active_cols].to_excel(writer, sheet_name='Currently Active', index=False)
                else:
                    pd.DataFrame(columns=active_cols).to_excel(writer, sheet_name='Currently Active', index=False)
                    
                pd.DataFrame(columns=log_columns).to_excel(writer, sheet_name='Permanent Log', index=False)
        except Exception as e:
            logger.error(f"Error creating excel workbook {target_file}: {e}")
            return
            
    # 2. Overwrite 'Currently Active' sheet
    try:
        book = load_workbook(target_file)
        if 'Currently Active' in book.sheetnames:
            book.remove(book['Currently Active'])
        book.save(target_file)
        book.close()
        
        with pd.ExcelWriter(target_file, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
            if not active_df.empty:
                for c in active_cols:
                    if c not in active_df.columns:
                        active_df[c] = None
                active_df[active_cols].to_excel(writer, sheet_name='Currently Active', index=False)
            else:
                pd.DataFrame(columns=active_cols).to_excel(writer, sheet_name='Currently Active', index=False)
    except Exception as e:
        logger.error(f"Error overwriting Currently Active sheet in {target_file}: {e}")

    # 3. Append to 'Permanent Log' sheet
    if new_crossovers:
        try:
            timestamp = datetime.datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S')
            log_entries = []
            for item in new_crossovers:
                entry = {
                    "Timestamp": timestamp,
                    "Timeframe": item["Timeframe"],
                    "Symbol": item["Symbol"],
                    "CMP": item["CMP"],
                    "Crossover Date": item["Crossover Date"],
                    "Days Since Crossover": item["Days Since Crossover"],
                    "Quantity": item["Quantity"],
                    "Invested Amount": item["Invested Amount"],
                    "First Target Price": item["First Target Price"],
                    "First Target EMA": item["First Target EMA"],
                    "Final Target Price": item["Final Target Price"],
                    "Final Target EMA": item["Final Target EMA"],
                    "Stop Loss Price": item["Stop Loss Price"],
                    "Stop Loss EMA": item["Stop Loss EMA"],
                    "Risk Amount": item["Risk Amount"]
                }
                log_entries.append(entry)
                
            log_df = pd.DataFrame(log_entries)
            
            book = load_workbook(target_file)
            sheet = book['Permanent Log']
            start_row = sheet.max_row + 1
            
            for r_idx, row in enumerate(log_df[log_columns].values, start=start_row):
                for c_idx, val in enumerate(row, start=1):
                    sheet.cell(row=r_idx, column=c_idx, value=val)
                    
            book.save(target_file)
            book.close()
            logger.info(f"Successfully appended {len(new_crossovers)} entries to Permanent Log in {target_file}.")
        except Exception as e:
            logger.error(f"Error appending to Permanent Log in {target_file}: {e}")

# Monitor tracked positions for Target/SL hit alerts
def check_tracked_positions(state, live_prices):
    tracked_positions = state.setdefault("tracked_positions", {})
    if not tracked_positions:
        return
        
    logger.info(f"Checking targets/SL for {len(tracked_positions)} tracked positions...")
    updated = False
    
    for sym in list(tracked_positions.keys()):
        pos = tracked_positions[sym]
        ltp = live_prices.get(sym)
        if not ltp:
            continue
            
        t1 = pos.get("t1", 0.0)
        t2 = pos.get("t2", 0.0)
        sl = pos.get("sl", 0.0)
        qty = pos.get("qty", 0)
        
        # 1. Check Stop Loss
        if ltp <= sl and not pos.get("sl_hit", False):
            pos["sl_hit"] = True
            updated = True
            msg = (
                f"⚠️ *Stop Loss Hit Alert!*\n\n"
                f"● *Stock*: **{sym}**\n"
                f"{industry_line(sym)}"
                f"● *Current Price*: {format_rs(ltp)}\n"
                f"● *Stop Loss Level*: {format_rs(sl)}\n"
                f"● *Quantity*: {qty}\n\n"
                f"💡 *Action*: Click below to sell and exit now:"
            )
            reply_markup = {
                "inline_keyboard": [
                    [{"text": f"🛑 Sell {qty} Qty", "callback_data": f"sell:{sym}:{qty}"}]
                ]
            }
            send_telegram_message(msg, reply_markup=reply_markup)
            
        # 2. Check Target 1
        elif ltp >= t1 and not pos.get("t1_hit", False):
            pos["t1_hit"] = True
            updated = True
            msg = (
                f"🎯 *Target 1 Met Alert!*\n\n"
                f"● *Stock*: **{sym}**\n"
                f"{industry_line(sym)}"
                f"● *Current Price*: {format_rs(ltp)}\n"
                f"● *Target 1 Level*: {format_rs(t1)}\n"
                f"● *Quantity*: {qty}\n\n"
                f"💡 *Action*: Click below to book profit now:"
            )
            reply_markup = {
                "inline_keyboard": [
                    [{"text": f"🛑 Sell {qty} Qty", "callback_data": f"sell:{sym}:{qty}"}]
                ]
            }
            send_telegram_message(msg, reply_markup=reply_markup)
            
        # 3. Check Target 2 (Final Target)
        elif ltp >= t2 and not pos.get("t2_hit", False):
            pos["t2_hit"] = True
            updated = True
            msg = (
                f"🎯 *Final Target Met Alert!*\n\n"
                f"● *Stock*: **{sym}**\n"
                f"{industry_line(sym)}"
                f"● *Current Price*: {format_rs(ltp)}\n"
                f"● *Final Target Level*: {format_rs(t2)}\n"
                f"● *Quantity*: {qty}\n\n"
                f"💡 *Action*: Click below to exit now:"
            )
            reply_markup = {
                "inline_keyboard": [
                    [{"text": f"🛑 Sell {qty} Qty", "callback_data": f"sell:{sym}:{qty}"}]
                ]
            }
            send_telegram_message(msg, reply_markup=reply_markup)
            
    if updated:
        save_state(state)

# Log daily trades in state file
def diary(event, symbol, qty, **fields):
    trade_diary.record(event, symbol, qty, when=datetime.datetime.now(IST), **fields)

def log_daily_trade(action, symbol, qty, price_or_pnl, confirmed=True, pnl_known=True):
    buying = action.lower() == "buy"
    diary(action.upper(), symbol, qty,
          price=price_or_pnl / qty if buying and qty else None,
          pnl=None if buying or not pnl_known else price_or_pnl,
          result="done" if confirmed else "not_confirmed")
    try:
        state = load_state()
        today_str = datetime.datetime.now(IST).strftime('%Y-%m-%d')
        daily_trades = state.setdefault("daily_trades", {})
        today_trades = daily_trades.setdefault(today_str, {"buys": [], "sells": []})
        if confirmed:       # a confirmed trade replaces an earlier "not confirmed" line for the same stock
            side = action.lower() + "s"
            today_trades[side] = [t for t in today_trades[side] if not (t["symbol"] == symbol and t.get("unconfirmed"))]
        
        if action.lower() == "buy":
            # Check if trade already logged today to prevent duplicate logs on re-clicks
            if not any(b["symbol"] == symbol and b["qty"] == qty for b in today_trades["buys"]):
                today_trades["buys"].append({
                    "symbol": symbol,
                    "qty": qty,
                    "invested": round(price_or_pnl, 2),
                    "time": datetime.datetime.now(IST).strftime('%H:%M:%S'),
                    **({} if confirmed else {"unconfirmed": True})
                })
        elif action.lower() == "sell":
            if not any(s["symbol"] == symbol and s["qty"] == qty for s in today_trades["sells"]):
                today_trades["sells"].append({
                    "symbol": symbol,
                    "qty": qty,
                    "pnl": round(price_or_pnl, 2),
                    "time": datetime.datetime.now(IST).strftime('%H:%M:%S'),
                    **({} if confirmed else {"unconfirmed": True})
                })
                # Update cumulative P&L (only for a sale the broker confirmed)
                if confirmed:
                    cum_pnl = state.setdefault("cumulative_pnl", 0.0)
                    state["cumulative_pnl"] = round(cum_pnl + price_or_pnl, 2)
        save_state(state)
        logger.info(f"Logged daily trade: {action.upper()} {symbol} (Qty: {qty})")
    except Exception as e:
        logger.error(f"Error logging daily trade: {e}")

# Compile and send the daily summary report to Telegram
def send_daily_summary(state, record=True):
    """record=False: on-demand (menu button). Does not mark today's 3:45 PM summary as sent."""
    global broker_client
    now = datetime.datetime.now(IST)
    today_str = now.strftime('%Y-%m-%d')
    
    logger.info("Generating Daily P&L Summary Report...")
    
    # Get today's trades from state
    daily_trades = state.get("daily_trades", {}).get(today_str, {"buys": [], "sells": []})
    buys = daily_trades.get("buys", [])
    sells = daily_trades.get("sells", [])
    
    # Calculate Total Profit Booked
    booked = [s for s in sells if not s.get("unconfirmed")]
    total_pnl = sum(s["pnl"] for s in booked)
    cum_pnl = state.get("cumulative_pnl", 0.0)
    
    msg = f"📊 *MACD Bot Daily Summary - {now.strftime('%b %d, %Y')}*\n\n"
    
    # 1. Booked Profits Section
    unsure = [f"• **{t['symbol']}**: {side} {t['qty']} Qty, not confirmed. Check your broker app.\n"
              for side, trades in (("BUY", buys), ("SELL", sells)) for t in trades if t.get("unconfirmed")]
    buys = [b for b in buys if not b.get("unconfirmed")]
    if booked:
        msg += "💰 *Profit Booked Today:*\n"
        for s in booked:
            msg += f"• **{s['symbol']}**: {s['qty']} Qty | Profit: {format_rs(s['pnl'])}\n"
        msg += f"↳ **Total Realized P&L: {format_rs(total_pnl)}**\n"
        msg += f"🏆 **Cumulative Realized P&L: {format_rs(cum_pnl)}**\n\n"
    else:
        msg += "💰 *Profit Booked Today:* None\n"
        msg += f"🏆 **Cumulative Realized P&L: {format_rs(cum_pnl)}**\n\n"
        
    # 2. New Buys Section
    if buys:
        msg += "🛒 *New Positions Entered Today:*\n"
        for b in buys:
            msg += f"• **{b['symbol']}**: {b['qty']} Qty | Invested: {format_rs(b['invested'])}\n"
        msg += "\n"
    else:
        msg += "🛒 *New Positions Entered Today:* None\n\n"
        
    if unsure:
        msg += "⚠️ *Sent but not confirmed:*\n" + "".join(unsure) + "\n"

    # 3. Portfolio Health Snapshot (Holdings & Positions)
    portfolio_details = ""
    total_holdings_value = 0.0
    total_unrealized_pnl = 0.0
    
    if broker_client and broker_client.logged_in:
        try:
            for row in open_rows():
                total_holdings_value += row["quantity"] * row["last_price"]
                total_unrealized_pnl += row["pnl"]
                portfolio_details += f"• **{row['tradingsymbol']}** ({row['kind']}): {row['quantity']} Qty | P&L: {format_rs(row['pnl'])}\n"
        except Exception as ex:
            logger.error(f"Error fetching portfolio snapshot for daily summary: {ex}")
            portfolio_details = "⚠️ *Failed to fetch live portfolio snapshot.*"
            
    if portfolio_details:
        msg += "📈 *Active Portfolio Snapshot:*\n"
        msg += portfolio_details
        msg += f"↳ **Total Portfolio Value: {format_rs(total_holdings_value)}**\n"
        msg += f"↳ **Unrealized MTM P&L: {format_rs(total_unrealized_pnl)}**\n"
    else:
        msg += "📈 *Active Portfolio Snapshot:* No open trades.\n"
        
    # Send message
    success = send_telegram_message(msg)
    if success and not record:
        return
    if success:
        with STATE_LOCK:
            latest = load_state()       # fresh copy: a command may have been saved while we were sending
            latest["last_summary_date"] = today_str
            save_state(latest)
        logger.info("Daily Summary report sent successfully.")
    else:
        logger.error("Failed to send Daily Summary report.")

# Scan current holdings and positions for 10% gain target
SELL_RETRY_MINUTES = 10
sell_retry_after = {}   # symbol -> time before which a rejected auto-sell is not retried
MAX_SELL_REJECTS = 2    # after this many clear rejections of one stock in a day, stop trying until tomorrow
sell_rejects = {}       # symbol -> (date, rejections that day)

def autosell_gave_up(symbol):
    day, count = sell_rejects.get(symbol, ("", 0))
    return day == datetime.datetime.now(IST).strftime('%Y-%m-%d') and count >= MAX_SELL_REJECTS

def held_symbols():
    """Stocks the owner put on hold: auto-sell never touches them."""
    return load_state().get("held", [])

def _squash(name):
    return "".join(ch for ch in name.upper() if ch.isalnum() or ch == "&")

def _words(name):
    return "".join(_squash(w) + " " for w in name.split())     # trailing space: only whole words match

def company_names():
    """{SYMBOL: company name as whole words}: the Nifty 500 list plus every NSE company (refreshed weekly)."""
    if not os.path.exists(NAMES_CACHE_FILE) or time.time() - os.path.getmtime(NAMES_CACHE_FILE) > 7 * 86400:
        try:
            r = requests.get(NAMES_LIST_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            r.raise_for_status()
            if r.text.startswith("SYMBOL"):
                with open(NAMES_CACHE_FILE, "w", encoding="utf-8") as f:
                    f.write(r.text)
        except Exception as e:
            logger.warning(f"Could not fetch the NSE company list: {e}")
    names = {}
    for path, symbol, company in ((NAMES_CACHE_FILE, "SYMBOL", "NAME OF COMPANY"), (CACHE_FILE, "Symbol", "Company Name")):
        try:
            with open(path, encoding="utf-8", newline="") as f:
                names.update({row[symbol].strip().upper(): _words(row[company]) for row in csv.DictReader(f)})
        except (OSError, KeyError, AttributeError):
            pass
    return names

def resolve_stocks(typed_names, owned):
    """'laurus labs, tcs infy' -> (["LAURUSLABS", "TCS", "INFY"], [problems to tell the owner])."""
    companies = company_names()
    known = set(companies) | set(owned)
    found, problems = [], []
    for chunk in typed_names.upper().split(","):
        words = [w.removesuffix("-EQ") for w in chunk.split()]
        if not words:
            continue
        joined = "".join(words)
        if joined in known:
            found.append(joined)
        elif all(w in known for w in words):
            found += words
        else:
            matches = sorted(s for s, name in companies.items() if name.startswith(_words(" ".join(words))))
            if len(matches) == 1:
                found += matches
            elif matches:
                problems.append(f"'{chunk.strip().lower()}' could be {', '.join(matches[:8])}. Send the one you mean.")
            elif len(words) == 1 or any(w in known for w in words):
                found += words             # a list with a typo: saved, and flagged "not found" below
            else:
                problems.append(f"'{chunk.strip().lower()}' not recognised. Nothing was changed for it. "
                                "Use the short name, or commas between stocks.")
    return found, problems

def handle_hold_command(text):
    """Handles: hold SYM [SYM ...] | unhold SYM [SYM ...] | holds"""
    parts = text.split()
    cmd = parts[0].lower()
    names, problems = [], []
    if len(parts) > 1 and cmd in ("hold", "unhold"):
        try:
            owned = {r["tradingsymbol"] for r in open_rows()}
        except Exception as e:
            logger.warning(f"Could not read holdings to match names: {e}")
            owned = set()
        names, problems = resolve_stocks(" ".join(parts[1:]), owned)
        if problems:
            send_telegram_message("⚠️ " + "\n⚠️ ".join(problems))
            if not names:
                return
    state = load_state()
    held = set(state.get("held", []))
    note = ""
    if cmd == "hold" and names:
        held |= set(names)
        try:
            missing = [n for n in names if n not in {r["tradingsymbol"] for r in open_rows()}]
            if missing:
                note = f"\n⚠️ {', '.join(missing)}: not found in your account. Check the spelling."
        except Exception as e:
            logger.warning(f"Could not check held names against the account: {e}")
            note = "\n(Could not check the names against your account. Check the spelling.)"
    elif cmd == "unhold" and names:
        held -= set(names)
        note = "\nAuto-sell may sell these right away if they are already at their target."
    elif cmd != "holds":
        send_telegram_message("Use: `hold TCS INFY`, `unhold TCS`, or `holds`.")
        return
    state["held"] = sorted(held)
    save_state(state)
    if set(held_symbols()) != held:     # read it back: auto-sell only knows what is in the file
        send_telegram_message("❌ Hold change NOT saved (the server could not write it). Auto-sell may still act. "
                              "Send `holds` to see what is really on hold.")
        return
    listed = ", ".join(state["held"]) or "nothing"
    send_telegram_message(f"✋ On hold (auto-sell will not touch): {listed}{note}")

def autosell_blocked(symbol):
    """True if an auto-sell order already went out today, was rejected a moment ago, or was rejected too often today."""
    now = datetime.datetime.now(IST)
    if symbol in held_symbols():
        return True
    if load_state().get("autosell_sent", {}).get(symbol) == now.strftime('%Y-%m-%d'):
        return True
    if autosell_gave_up(symbol):   # rejected too often today
        return True
    return symbol in sell_retry_after and now < sell_retry_after[symbol]

def note_autosell(symbol, accepted):
    now = datetime.datetime.now(IST)
    if not accepted:
        today = now.strftime('%Y-%m-%d')
        day, count = sell_rejects.get(symbol, (today, 0))
        sell_rejects[symbol] = (today, (count if day == today else 0) + 1)
        sell_retry_after[symbol] = now + datetime.timedelta(minutes=SELL_RETRY_MINUTES)
        return
    state = load_state()
    state.setdefault("autosell_sent", {})[symbol] = now.strftime('%Y-%m-%d')
    save_state(state)

def get_sell_rule(symbol):
    """Per-stock sell rule saved from Telegram, or None for the default 10% gain rule."""
    return load_state().get("custom_sell", {}).get(str(symbol).upper())

_etf_memo = None    # (day, set of ETF symbols or None, when fetched)

def etf_symbols():
    """NSE's ETF list, fetched once a day. Saved copy if NSE is down. None = we do not know."""
    global _etf_memo
    today = datetime.datetime.now(IST).strftime('%Y-%m-%d')
    if _etf_memo and _etf_memo[0] == today and (_etf_memo[1] is not None or time.time() - _etf_memo[2] < 600):
        return _etf_memo[1]
    def parse(text):
        names = {line.split(",")[0].strip().upper() for line in text.splitlines()[1:]}
        return names - {""} or None
    found = None
    try:
        r = requests.get(ETF_LIST_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        r.raise_for_status()
        if r.text.startswith("Symbol"):
            found = parse(r.text)
        if found:
            with open(ETF_CACHE_FILE, "w", encoding="utf-8") as f:
                f.write(r.text)
    except Exception as e:
        logger.warning(f"Could not fetch the NSE ETF list: {e}")
    if not found:
        try:
            with open(ETF_CACHE_FILE, encoding="utf-8") as f:
                found = parse(f.read())
        except OSError:
            pass
    _etf_memo = (today, found, time.time())
    return found

def is_company_share(symbol, isin=""):
    """Auto-sell touches company shares only: never ETFs or gold bonds. Not sure = do not sell."""
    if isin:
        return not isin.upper().startswith(("INF", "IN0"))      # INF = fund units, IN0 = government bonds
    etfs = etf_symbols()
    return etfs is not None and symbol not in etfs

def sell_due(rule, pnl, last_price, qty):
    """True if a holding/position should be auto-sold. rule=None means default."""
    if rule is None:
        paid = qty * last_price - pnl if last_price else 0   # pnl = (last - average) * qty
        return paid > 0 and pnl >= round(paid * DEFAULT_SELL_PERCENT / 100, 2)
    if rule["type"] == "profit":
        return pnl >= rule["value"]
    return bool(last_price) and last_price >= rule["value"]  # type == "price"

def clear_sell_rule(symbol):
    state = load_state()
    rules = state.get("custom_sell", {})
    if rules.pop(str(symbol).upper(), None) is not None:
        save_state(state)

def handle_sell_command(text):
    """Handles: setsell SYMBOL 800 | setsell SYMBOL @1250 | clearsell SYMBOL | sells"""
    parts = text.split()
    cmd = parts[0].lower()
    state = load_state()
    rules = state.setdefault("custom_sell", {})
    if cmd == "sells":
        on_hold = f"\n✋ On hold (never auto-sold): {', '.join(held_symbols())}" if held_symbols() else ""
        if not rules:
            send_telegram_message(f"No custom sell rules. Every stock sells at a {DEFAULT_SELL_PERCENT:.0f}% gain.{on_hold}")
        else:
            lines = [f"{k}: " + (f"profit Rs.{v['value']:.2f}" if v["type"] == "profit" else f"price Rs.{v['value']:.2f}") for k, v in rules.items()]
            send_telegram_message("Custom sell rules:\n" + "\n".join(lines) + f"\nAll others: {DEFAULT_SELL_PERCENT:.0f}% gain." + on_hold)
        return
    if cmd == "clearsell" and len(parts) == 2:
        sym = parts[1].upper()
        if rules.pop(sym, None) is not None:
            save_state(state)
            send_telegram_message(f"Custom sell removed for {sym}. It now sells at a {DEFAULT_SELL_PERCENT:.0f}% gain.")
        else:
            send_telegram_message(f"No custom sell rule found for {sym}.")
        return
    if cmd == "setsell" and len(parts) == 3:
        sym, raw = parts[1].upper(), parts[2]
        kind = "price" if raw.startswith("@") else "profit"
        try:
            value = float(raw.lstrip("@"))
            if value <= 0:
                raise ValueError
        except ValueError:
            send_telegram_message("Invalid number. Example: `setsell TCS 800` (profit Rs.800) or `setsell TCS @4200` (sell at price Rs.4200).")
            return
        rules[sym] = {"type": kind, "value": value}
        save_state(state)
        note = ""
        what = f"profit reaches Rs.{value:.2f}" if kind == "profit" else f"price reaches Rs.{value:.2f}"
        if sym in (etf_symbols() or ()):
            note += f"\n⚠️ {sym} is an ETF, so it will NOT auto-sell. Use the Sell button or your broker app."
        if sym in held_symbols():
            note += f"\n⚠️ {sym} is on hold, so nothing will auto-sell until you send `unhold {sym}`."
        send_telegram_message(f"Custom sell saved for {sym}: auto-sell when {what}. Other stocks still sell at a {DEFAULT_SELL_PERCENT:.0f}% gain.{note}")
        return
    send_telegram_message("Use: `setsell SYMBOL 800` (profit), `setsell SYMBOL @4200` (price), `clearsell SYMBOL`, or `sells`.")

def sold_today_qty(positions_data):
    """Shares of each holding sold today: they show as a negative CNC NSE position, while the
    holdings list still shows them until settlement."""
    sold = {}
    for pos in positions_data.get("net", []):
        if pos.get("product", "CNC") == "CNC" and pos.get("exchange", "NSE") == "NSE" and pos["quantity"] < 0:
            sold[pos["tradingsymbol"]] = sold.get(pos["tradingsymbol"], 0) - pos["quantity"]
    return sold

def open_rows():
    """What is really still held: holdings less shares sold today, plus today's open positions. Reads only."""
    positions_data = broker_client.positions()
    sold_left = sold_today_qty(positions_data)     # sold today: take off the holdings rows below
    out = []
    for h in broker_client.holdings():
        symbol, held = h["tradingsymbol"], h["quantity"]
        gone = min(held, sold_left.get(symbol, 0))
        sold_left[symbol] = sold_left.get(symbol, 0) - gone   # a stock can come in more than one row
        qty = held - gone
        if qty > 0:
            out.append({"tradingsymbol": symbol, "quantity": qty, "kind": "Holding",
                        "pnl": h.get("pnl", 0.0) * qty / held, "last_price": h.get("last_price", 0.0)})
    for pos in positions_data.get("net", []):
        if pos["quantity"] > 0:
            out.append({"tradingsymbol": pos["tradingsymbol"], "quantity": pos["quantity"], "kind": "Position",
                        "pnl": pos.get("unrealised", 0.0), "last_price": pos.get("last_price", 0.0)})
    return out

def autosell_failed_text(kind, symbol, qty, msg):
    """Telegram text for an auto-sell that did not clearly go through: headline, what happened, what next."""
    if msg.startswith("UNCERTAIN:"):
        return (f"⚠️ *Auto-Sell UNCLEAR: {symbol}* ({kind}, {qty} shares)\n\n"
                f"● *What happened*: `{msg}`\n"
                f"● *Next*: the bot will NOT try again today. Check your {broker_client.name} app to see if it sold.")
    if autosell_gave_up(symbol):
        nxt = f"nothing was sold. Rejected {MAX_SELL_REJECTS} times today, so the bot is giving up for today."
    else:
        nxt = f"nothing was sold. The bot tries again in {SELL_RETRY_MINUTES} minutes."
    return (f"❌ *Auto-Sell NOT done: {symbol}* ({kind}, {qty} shares)\n\n"
            f"● *Reason*: `{msg}`\n"
            f"● *Next*: {nxt}")

def drop_sold(tracked_positions, symbol, qty, fill):
    """Stop tracking a sold stock; after a part fill keep watching what was not sold."""
    if fill and fill["state"] == "filled" and fill["qty"] < qty:
        pos = tracked_positions[symbol]
        pos["qty"] = max(pos.get("qty", qty) - fill["qty"], 0)
        if pos["qty"]:
            return
    del tracked_positions[symbol]

def record_autosell(kind, symbol, qty, pnl, fill):
    """Log an accepted auto-sell and return the Telegram text. Only a filled order counts as profit booked."""
    pending = bool(fill) and fill["state"] == "pending"
    part = ""
    if fill and not pending and fill["qty"] < qty:     # part filled, rest cancelled
        part = f" Only {fill['qty']} of {qty} sold; the other {qty - fill['qty']} were NOT."
        pnl, qty = pnl * fill["qty"] / qty, fill["qty"]
    log_daily_trade("sell", symbol, qty, pnl, confirmed=not pending)
    if pending:
        head = f"⚠️ *Auto-Sell SENT, NOT CONFIRMED: {symbol}* ({kind})"
        profit, status = "Expected profit", f"Order {fill['order_id']} not filled yet. Check your {broker_client.name} app."
    elif fill:
        head = f"✅ *Auto-Sell DONE: {symbol}* ({kind})"
        profit, status = "Profit Booked", f"SOLD (order {fill['order_id']}).{part}"
    else:
        head = f"✅ *Auto-Sell SENT: {symbol}* ({kind})"
        profit, status = "Profit Booked", f"Sell order sent to {broker_client.name}. Please check it filled."
    return (f"{head}\n\n● *Stock*: **{symbol}**\n● *Quantity*: {qty}\n"
            f"● *{profit}*: {format_rs(pnl)}\n● *Status*: {status}")

@_locked
def check_and_autosell_holdings():
    global broker_client
    if not broker_client or not broker_client.logged_in:
        logger.info("Auto-sell check skipped: broker client is not logged in.")
        return

    logger.info(f"Scanning current holdings & positions for the {DEFAULT_SELL_PERCENT:.0f}% gain target...")
    processed_sells = set()
    
    try:
        # Shares of a holding already sold today show up as a negative CNC position, while the
        # holdings list still shows them until settlement. Read positions first so they are not sold twice.
        positions_data = broker_client.positions()
        sold_today = sold_today_qty(positions_data)

        # 1. Scan Holdings (multi-day settled positions)
        holdings = broker_client.holdings()
        for holding in holdings:
            symbol = holding["tradingsymbol"]
            held = holding["quantity"]
            qty = held - sold_today.get(symbol, 0)     # only what is still free to sell
            pnl = holding.get("pnl", 0.0) * qty / held if held > 0 and qty > 0 else 0.0
            
            if qty > 0 and symbol not in processed_sells and is_company_share(symbol, holding.get("isin", "")) and not autosell_blocked(symbol) and sell_due(get_sell_rule(symbol), pnl, holding.get("last_price", 0.0), qty):
                logger.info(f"🤖 Auto-sell trigger (Holding): {symbol} has Rs. {pnl:.2f} profit (sell rule met). Placing market sell order...")
                processed_sells.add(symbol)
                
                success, msg, fill = execute_broker_order("sell", symbol, qty)
                note_autosell(symbol, success or msg.startswith("UNCERTAIN:"))  # unsure = may be live: do not retry today
                if msg.startswith("UNCERTAIN:") or (fill and fill["state"] == "pending"):
                    tap_block_until[("sell", symbol)] = time.time() + TAP_BLOCK_UNSURE_SECONDS
                if success:
                    send_telegram_message(record_autosell("holding", symbol, qty, pnl, fill))
                    # Clean up tracked positions state if tracked locally
                    state = load_state()
                    tracked_positions = state.setdefault("tracked_positions", {})
                    if symbol in tracked_positions:
                        drop_sold(tracked_positions, symbol, qty, fill)
                        save_state(state)
                else:
                    send_telegram_message(autosell_failed_text("holding", symbol, qty, msg))

        # 2. Scan Positions (same-day open positions)
        net_positions = positions_data.get("net", [])
        for pos in net_positions:
            symbol = pos["tradingsymbol"]
            qty = pos["quantity"]
            pnl = pos.get("unrealised", 0.0)
            if pos.get("product", "CNC") != "CNC" or pos.get("exchange", "NSE") != "NSE":
                continue
            
            if qty > 0 and symbol not in processed_sells and is_company_share(symbol, pos.get("isin", "")) and not autosell_blocked(symbol) and sell_due(get_sell_rule(symbol), pnl, pos.get("last_price", 0.0), qty):
                logger.info(f"🤖 Auto-sell trigger (Position): {symbol} has Rs. {pnl:.2f} profit (sell rule met). Placing market sell order...")
                processed_sells.add(symbol)
                
                success, msg, fill = execute_broker_order("sell", symbol, qty)
                note_autosell(symbol, success or msg.startswith("UNCERTAIN:"))  # unsure = may be live: do not retry today
                if msg.startswith("UNCERTAIN:") or (fill and fill["state"] == "pending"):
                    tap_block_until[("sell", symbol)] = time.time() + TAP_BLOCK_UNSURE_SECONDS
                if success:
                    send_telegram_message(record_autosell("position", symbol, qty, pnl, fill))
                    # Clean up tracked positions state if tracked locally
                    state = load_state()
                    tracked_positions = state.setdefault("tracked_positions", {})
                    if symbol in tracked_positions:
                        drop_sold(tracked_positions, symbol, qty, fill)
                        save_state(state)
                else:
                    send_telegram_message(autosell_failed_text("position", symbol, qty, msg))
    except Exception as e:
        logger.error(f"Error checking holdings/positions for auto-sell: {e}")

# Run One Full Scan Cycle
def run_scan_cycle(state):
    logger.info("Starting a new scan cycle...")
    
    # Check session validity if the client is initialized and logged in
    global broker_client
    if broker_client and broker_client.logged_in:
        if not broker_client.validate_session():
            logger.warning("Broker session expired during scan cycle.")
            trigger_broker_login(force=False)
    else:
        retry_auto_login_if_needed()

    # 1. Fetch symbols
    symbols = get_nifty500_symbols()
    if not symbols:
        logger.error("No Nifty 500 symbols found!")
        return
        
    # 2. Fetch live prices in parallel
    live_prices = fetch_all_live_prices(symbols)
    valid_symbols = list(live_prices.keys())
    
    # 3. Fetch historical daily series in chunks
    historical_data = download_historical_data(valid_symbols)
    
    # 4. Fetch historical weekly series in chunks
    historical_weekly_data = download_historical_weekly_data(valid_symbols) if ENABLE_WEEKLY_SCAN else {}
    
    send_rechecks(live_prices, historical_data)     # before this scan queues new ones

    active_list = []
    new_crossovers = []

    # Migrate alerted_crossovers in state if needed
    alerted_crossovers = state.setdefault("alerted_crossovers", {})
    if alerted_crossovers and not any(k in alerted_crossovers for k in ["Daily", "Weekly"]):
        old_dict = alerted_crossovers.copy()
        alerted_crossovers.clear()
        alerted_crossovers["Daily"] = old_dict
        alerted_crossovers["Weekly"] = {}
    elif not alerted_crossovers:
        alerted_crossovers["Daily"] = {}
        alerted_crossovers["Weekly"] = {}
        
    alerted_daily = alerted_crossovers.setdefault("Daily", {})
    alerted_weekly = alerted_crossovers.setdefault("Weekly", {})
    
    # Daily Scan
    logger.info("Analyzing daily stock data...")
    for sym in valid_symbols:
        close_series = historical_data.get(sym)
        if close_series is None or close_series.empty:
            continue
            
        ltp = live_prices[sym]
        
        try:
            res = analyze_stock(sym, close_series, ltp, timeframe="daily")
            if res is None:
                continue
                
            # If stock crosses bearish, we clean up state so it can be re-triggered next time
            if res["action"] == "drop":
                if sym in alerted_daily:
                    del alerted_daily[sym]
                continue
                
            if res["action"] == "active":
                data = res["data"]
                active_list.append(data)
                
                # Check if this crossover is fresh and needs alerting
                crossover_date = data["Crossover Date"]
                last_alerted_date = alerted_daily.get(sym)
                
                if last_alerted_date != crossover_date:
                    # New fresh crossover!
                    new_crossovers.append(data)
                    alerted_daily[sym] = crossover_date
                    fundamentals.prefetch(sym)      # in the background; the alert does not wait for it
                    
        except Exception as e:
            logger.error(f"Error analyzing daily symbol {sym}: {e}")
            
    # Weekly Scan
    logger.info("Analyzing weekly stock data..." if ENABLE_WEEKLY_SCAN else "Weekly scan is OFF (daily only).")
    for sym in (valid_symbols if ENABLE_WEEKLY_SCAN else []):
        close_series = historical_weekly_data.get(sym)
        if close_series is None or close_series.empty:
            continue
            
        ltp = live_prices[sym]
        
        try:
            res = analyze_stock(sym, close_series, ltp, timeframe="weekly")
            if res is None:
                continue
                
            # If stock crosses bearish, we clean up state so it can be re-triggered next time
            if res["action"] == "drop":
                if sym in alerted_weekly:
                    del alerted_weekly[sym]
                continue
                
            if res["action"] == "active":
                data = res["data"]
                active_list.append(data)
                
                # Check if this crossover is fresh and needs alerting
                crossover_date = data["Crossover Date"]
                last_alerted_date = alerted_weekly.get(sym)
                
                if last_alerted_date != crossover_date:
                    # New fresh crossover!
                    new_crossovers.append(data)
                    alerted_weekly[sym] = crossover_date
                    
        except Exception as e:
            logger.error(f"Error analyzing weekly symbol {sym}: {e}")
            
    # 5. Save state: merge only what the scan owns into the latest file
    with STATE_LOCK:
        latest = load_state()
        latest["alerted_crossovers"] = state["alerted_crossovers"]
        save_state(latest)
    
    # 6. Update Excel Workbook
    update_excel_sheets(active_list, new_crossovers)
    
    # 7. Alert Telegram
    logger.info(f"Completed scan. Active: {len(active_list)}. New crossovers: {len(new_crossovers)}.")
    unsent = []
    for item in new_crossovers:
        tf = item["Timeframe"]
        period_unit = "days" if tf == "Daily" else "weeks"
        numbers = fundamentals.cached(item["Symbol"])
        msg = (
            f"📢 *New {tf} Bullish Signal Detected!*\n\n"
            f"● *Stock*: **{item['Symbol']}**\n"
            f"{industry_line(item['Symbol'])}"
            f"● *CMP*: {format_rs(item['CMP'])}\n"
            f"● *MACD*: {macd_tick(item['MACD Gap'], item['CMP'])}\n"
            f"● *Crossover Date*: `{item['Crossover Date']}` ({item['Days Since Crossover']} {period_unit} ago)\n"
            f"● *Quantity to Buy*: **{item['Quantity']}** (Capital: ₹25,000)\n"
            f"● *Invested Amount*: {format_rs(item['Invested Amount'])}\n\n"
            f"🎯 *First Target*: **{format_rs(item['First Target Price'])}** ({item['First Target EMA']})\n"
            f"  ↳ Expected Profit: {format_rs(item['Profit T1'])}\n"
            f"🎯 *Final Target*: **{format_rs(item['Final Target Price'])}** ({item['Final Target EMA']})\n"
            f"  ↳ Expected Profit: {format_rs(item['Profit Final'])}\n"
            f"🛑 *Stop Loss*: **{format_rs(item['Stop Loss Price'])}** ({item['Stop Loss EMA']})\n"
            f"  ↳ Risk Amount: {format_rs(item['Risk Amount'])}\n\n"
            f"{fundamentals_block(item['Symbol'], numbers)}\n"
            f"💡 *Action*: If you buy it now at CMP of {format_rs(item['CMP'])}, these number of quantities ({item['Quantity']}), "
            f"the expected profit is {format_rs(item['Profit T1'])} (Target 1) or {format_rs(item['Profit Final'])} (Final Target) "
            f"with a stop loss of {format_rs(item['Stop Loss Price'])} basis the above conditions."
        )
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": f"🛒 Buy {item['Quantity']} Qty", "callback_data": f"buy:{item['Symbol']}:{item['Quantity']}:{item['First Target Price']:.2f}:{item['Final Target Price']:.2f}:{item['Stop Loss Price']:.2f}"},
                    {"text": f"🛑 Sell {item['Quantity']} Qty", "callback_data": f"sell:{item['Symbol']}:{item['Quantity']}"}
                ],
                [
                    {"text": "➖ 50%", "callback_data": f"qty_half:{item['Symbol']}:{item['Quantity']}:{item['First Target Price']:.2f}:{item['Final Target Price']:.2f}:{item['Stop Loss Price']:.2f}"},
                    {"text": "➕ Double", "callback_data": f"qty_double:{item['Symbol']}:{item['Quantity']}:{item['First Target Price']:.2f}:{item['Final Target Price']:.2f}:{item['Stop Loss Price']:.2f}"},
                    {"text": "✏️ Custom", "callback_data": f"qty_custom:{item['Symbol']}:{item['First Target Price']:.2f}:{item['Final Target Price']:.2f}:{item['Stop Loss Price']:.2f}"}
                ]
            ]
        }
        if not send_telegram_message(msg, reply_markup=reply_markup):
            unsent.append((tf, item["Symbol"]))
        else:
            diary("SIGNAL", item["Symbol"], item["Quantity"], price=item["CMP"])
            if tf == "Daily":
                queue_recheck(item["Symbol"], historical_data.get(item["Symbol"]), live_prices.get(item["Symbol"]),
                              show_fundamentals=numbers is None)
        time.sleep(1.0) # small sleep to avoid telegram rate limits

    with STATE_LOCK:
        latest = load_state()
        # An alert Telegram did not accept is forgotten, so the next scan sends it again
        for tf, sym in unsent:
            latest["alerted_crossovers"].get(tf, {}).pop(sym, None)
        if unsent:
            save_state(latest)
        # Check live prices for tracked positions (Targets / Stop Loss met alerts)
        check_tracked_positions(latest, live_prices)

    # Heartbeat for the watchman: only when most stocks actually had prices and history
    have_history = sum(1 for s in valid_symbols if historical_data.get(s) is not None)
    if have_history >= 0.8 * len(symbols):
        with open(HEARTBEAT_FILE, "w") as f:
            f.write(datetime.datetime.now(IST).isoformat())
    else:
        logger.error(f"Scan got data for only {have_history} of {len(symbols)} stocks.")

# Is the NSE open right now? Weekends, holidays and your openday/closeday changes: see market_calendar.py
def is_market_hours():
    return market_calendar.is_open(datetime.datetime.now(IST))

def summary_due(now):
    """Daily summary: on trading days, from 3:45 PM, or 15 minutes after a late special session ends."""
    hours = market_calendar.session(now.date())
    if not hours:
        return False
    after_close = (datetime.datetime.combine(now.date(), hours[1]) + datetime.timedelta(minutes=15)).time()
    return now.time() >= max(datetime.time(15, 45), after_close)

# Remember the broker session so a restart can reuse it
def save_broker_login(access_token):
    with STATE_LOCK:
        state = load_state()
        state["broker_access_token"] = access_token
        state["last_login_date"] = datetime.datetime.now(IST).strftime('%Y-%m-%d')
        save_state(state)
    logger.info(f"Successfully cached {broker_client.name} access token in state.")

# After a failed automatic login the session stays logged out; try again on later scans, not faster than this
AUTOLOGIN_RETRY_SECONDS = 600
_last_autologin_try = 0.0

def retry_auto_login_if_needed():
    global _last_autologin_try
    if not (broker_client and getattr(broker_client, "can_auto_login", False)) or broker_client.logged_in:
        return False
    if time.time() - _last_autologin_try < AUTOLOGIN_RETRY_SECONDS:
        return False
    _last_autologin_try = time.time()
    return trigger_broker_login(force=False)

# mStock's pass dies overnight. Get a new one on each trading day; on holidays the owner taps Login.
DAILY_LOGIN_AT = datetime.time(9, 0)    # India time

def daily_login_if_due(now):
    global _last_autologin_try
    if not (broker_client and getattr(broker_client, "can_auto_login", False)) or now.time() < DAILY_LOGIN_AT:
        return
    if not market_calendar.session(now.date()):
        return
    if load_state().get("last_login_date") == now.strftime('%Y-%m-%d'):
        return
    if time.time() - _last_autologin_try < AUTOLOGIN_RETRY_SECONDS:
        return
    _last_autologin_try = time.time()
    trigger_broker_login(force=False)   # says success or (once a day) failure on Telegram

# Log in with no human when the broker can make its own login code (mStock TOTP + secret in .env)
def try_auto_login():
    token = broker_client.auto_login()
    if not token:
        return False
    save_broker_login(token)
    send_telegram_message(f"✅ *{broker_client.name} Login Successful!* Session is active (automatic).")
    return True

# Trigger login sequence to prompt for broker login on Telegram
def trigger_broker_login(force=False):
    global broker_client

    # Load state to check daily limit
    state = load_state()
    today_str = datetime.datetime.now(IST).strftime('%Y-%m-%d')

    if broker_client and getattr(broker_client, "can_auto_login", False):
        if try_auto_login():
            return True
        if not force:
            # Warn once a day, not on every scan, then wait for the next scan to try again
            state = load_state()   # fresh copy: the login attempt took a while, a command may have been saved meanwhile
            if state.get("last_autologin_fail_date") != today_str:
                state["last_autologin_fail_date"] = today_str
                save_state(state)
                send_telegram_message(
                    f"⚠️ *{broker_client.name} automatic login failed*\n"
                    "The bot will keep trying on each scan. mStock is often in maintenance at weekends.\n"
                    "👉 Send `login` to enter the code yourself."
                )
            return False

    if not force:
        last_login_prompt_date = state.get("last_login_prompt_date")
        if last_login_prompt_date == today_str:
            logger.info("A login prompt was already sent today. Skipping auto-prompt to avoid spam.")
            send_telegram_message(
                f"⚠️ *{broker_client.name if broker_client else 'Broker'} Session Expired*\n"
                "Auto-login prompt skipped to avoid duplicate alerts today.\n"
                "👉 Send `login` to start the login manually."
            )
            return False

    if not broker_client:
        return False

    msg = broker_client.login_prompt()
    if msg:
        send_telegram_message(msg)

        # Save today's date as the last prompt date (fresh copy: login_prompt made network calls)
        with STATE_LOCK:
            state = load_state()
            state["last_login_prompt_date"] = today_str
            save_state(state)
        return True
    else:
        send_telegram_message(f"❌ Failed to start the {broker_client.name} login. Send `login` to try again.")
        return False

# "Accepted" is not "done": ask the order book what happened to the order
ORDER_CHECK_TRIES = 4
ORDER_CHECK_WAIT = 2                  # seconds between tries
TAP_BLOCK_SECONDS = 60                # a repeat Buy/Sell tap inside this time is ignored
TAP_BLOCK_UNSURE_SECONDS = 600        # longer when the first order's fate is unknown
tap_block_until: dict = {}            # (action, symbol) -> time.time() until which a repeat tap is ignored

def check_order(message, qty):
    """What happened to an accepted order: {"state": "filled" | "rejected" | "pending", "qty", "price", "reason",
    "order_id"}. None if this broker has no order book (then "accepted" is all we know)."""
    read_book = getattr(broker_client, "orders", None)
    if not callable(read_book):
        return None
    order_id = message.rsplit(" ", 1)[-1]
    result = {"state": "pending", "qty": qty, "price": 0.0, "reason": "", "order_id": order_id}
    for attempt in range(ORDER_CHECK_TRIES):
        if attempt:
            time.sleep(ORDER_CHECK_WAIT)
        try:
            row = next((o for o in read_book() if o["order_id"] == order_id), None)
        except Exception as e:
            logger.warning(f"Could not read the order book for order {order_id}: {e}")
            continue
        if not row:
            continue
        status, filled = row["status"].lower(), row["filled"]
        ended = "reject" in status or "cancel" in status
        if filled >= qty or (ended and filled > 0) or status in ("complete", "traded"):
            return {**result, "state": "filled", "qty": filled or qty, "price": row["average_price"]}
        if ended:
            return {**result, "state": "rejected", "reason": row["message"] or row["status"]}
    return result

# Execute market order using the configured broker client
def execute_broker_order(action, symbol, qty):
    """Returns (success, message, fill). fill is check_order()'s result, or None."""
    global broker_client
    if not broker_client or not broker_client.logged_in:
        return False, "Broker client is not logged in.", None
    
    exchange = "NSE"
    success, message = broker_client.place_order(symbol, exchange, qty, action.upper())
    fill = check_order(message, qty) if success else None
    logger.info(f"Order result for {action.upper()} {symbol}: success={success} {message} {fill}")
    if not success:
        diary(action.upper(), symbol, qty, result="unclear" if message.startswith("UNCERTAIN:") else "refused", reason=message)
    if fill and fill["state"] == "rejected":
        diary(action.upper(), symbol, qty, result="refused", reason=fill["reason"])
        return False, f"Rejected by {broker_client.name}: {fill['reason']}", fill
    if success and action.lower() == "sell" and not (fill and fill["state"] == "pending"):
        clear_sell_rule(symbol)
    return success, message, fill

# Process callback query (button click)
@_locked
def handle_callback_query(callback_query):
    query_id = callback_query["id"]
    chat_id = callback_query["message"]["chat"]["id"]
    message_id = callback_query["message"]["message_id"]
    data = callback_query.get("data", "")
    
    if str(chat_id) != str(TELEGRAM_ADMIN_ID):
        return
        
    if data.startswith("qty_half:") or data.startswith("qty_double:"):
        parts = data.split(":")
        action = parts[0]
        symbol = parts[1]
        qty = int(parts[2])
        t1 = float(parts[3]) if len(parts) > 3 else 0.0
        t2 = float(parts[4]) if len(parts) > 4 else 0.0
        sl = float(parts[5]) if len(parts) > 5 else 0.0
        
        if action == "qty_half":
            new_qty = max(1, qty // 2)
        else:
            new_qty = qty * 2
            
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": f"🛒 Buy {new_qty} Qty", "callback_data": f"buy:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                    {"text": f"🛑 Sell {new_qty} Qty", "callback_data": f"sell:{symbol}:{new_qty}"}
                ],
                [
                    {"text": "➖ 50%", "callback_data": f"qty_half:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                    {"text": "➕ Double", "callback_data": f"qty_double:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                    {"text": "✏️ Custom", "callback_data": f"qty_custom:{symbol}:{t1:.2f}:{t2:.2f}:{sl:.2f}"}
                ]
            ]
        }
        
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageReplyMarkup",
            json={
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": reply_markup
            }
        )
        
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
            json={"callback_query_id": query_id, "text": f"Quantity updated to {new_qty}."}
        )
        return
        
    elif data.startswith("qty_custom:"):
        parts = data.split(":")
        symbol = parts[1]
        t1 = float(parts[2]) if len(parts) > 2 else 0.0
        t2 = float(parts[3]) if len(parts) > 3 else 0.0
        sl = float(parts[4]) if len(parts) > 4 else 0.0
        
        state = load_state()
        state["waiting_for_custom_qty"] = {
            "symbol": symbol,
            "message_id": message_id,
            "t1": t1,
            "t2": t2,
            "sl": sl
        }
        save_state(state)
        
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
            json={"callback_query_id": query_id, "text": "Waiting for custom quantity input..."}
        )
        
        send_telegram_message(f"✏️ *Custom Quantity for {symbol}*\n\nPlease reply by typing the custom quantity number (e.g. `15`), or type `cancel` to abort.")
        return
        
    elif data.startswith("buy:") or data.startswith("sell:"):
        parts = data.split(":")
        action = parts[0]
        symbol = parts[1]
        qty = int(parts[2])
        
        # Parse Targets and Stop Loss values if present
        t1 = float(parts[3]) if len(parts) > 3 else 0.0
        t2 = float(parts[4]) if len(parts) > 4 else 0.0
        sl = float(parts[5]) if len(parts) > 5 else 0.0
        
        wait = tap_block_until.get((action, symbol), 0) - time.time()
        if wait > 0:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
                          json={"callback_query_id": query_id, "text": "Ignored: already sent."})
            send_telegram_message(f"✋ Ignored a repeat {action.upper()} tap for {symbol}: an order was just sent. "
                                  f"Check your broker app. Tap again after {int(wait) + 1} seconds if you really want another.")
            return

        # Acknowledge callback query
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
            json={"callback_query_id": query_id, "text": f"Processing {action.upper()} order..."}
        )
        
        send_telegram_message(f"⏳ Placing market {action.upper()} order for {qty} shares of {symbol}...")
        
        success, err_message, fill = execute_broker_order(action, symbol, qty)
        pending = bool(fill) and fill["state"] == "pending"
        unsure = pending or err_message.startswith("UNCERTAIN:")
        if success or unsure:
            tap_block_until[(action, symbol)] = time.time() + (TAP_BLOCK_UNSURE_SECONDS if unsure else TAP_BLOCK_SECONDS)
        if unsure and action == "sell":
            note_autosell(symbol, True)     # that sell may still happen: auto-sell must not send a second one today
        
        if success:
            note = f"[Executed: {action.upper()} {qty} Qty]"
            if pending:
                note = f"[Sent, not confirmed: {action.upper()} {qty} Qty]"
                send_telegram_message(f"⚠️ {action.upper()} {qty} {symbol} was sent but is NOT CONFIRMED yet "
                                      f"(order {fill['order_id']}). Check your {broker_client.name} app.")
            elif fill:
                qty = fill["qty"]           # may be less than asked for
                done = "BOUGHT" if action == "buy" else "SOLD"
                at = f" at {format_rs(fill['price'])}" if fill["price"] else ""
                note = f"[{done} {qty} Qty{at}]"
                asked = int(parts[2])
                part = f" Only {qty} of {asked}; the other {asked - qty} were NOT {done.lower()}." if qty < asked else ""
                send_telegram_message(f"✅ {done} {qty} {symbol}{at} (order {fill['order_id']}).{part}")
            original_text = callback_query["message"].get("text", "")
            new_text = original_text + "\n\n" + note
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageText",
                json={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": new_text
                }
            )
            
            # Manage tracked positions state and log daily trade
            state = load_state()
            if action == "buy":
                # Fetch current live price to log purchase price
                _, ltp = fetch_live_ltp(symbol)
                buy_price = (fill and fill["price"]) or ltp or 0.0
                invested = (buy_price * qty) if buy_price else 0.0
                
                state.get("autosell_sent", {}).pop(symbol, None)
                tracked_positions = state.setdefault("tracked_positions", {})
                tracked_positions[symbol] = {
                    "symbol": symbol,
                    "qty": qty,
                    "buy_price": buy_price,
                    "t1": t1,
                    "t2": t2,
                    "sl": sl,
                    "t1_hit": False,
                    "t2_hit": False,
                    "sl_hit": False
                }
                save_state(state)
                log_daily_trade("buy", symbol, qty, invested, confirmed=not pending)
            elif action == "sell":
                tracked_positions = state.setdefault("tracked_positions", {})
                pnl = 0.0
                pnl_known = False
                if symbol in tracked_positions:
                    pos = tracked_positions[symbol]
                    _, ltp = fetch_live_ltp(symbol)
                    buy_price = pos.get("buy_price", 0.0)
                    sold_at = (fill and fill["price"]) or ltp
                    if buy_price > 0 and sold_at:
                        pnl = (sold_at - buy_price) * qty
                        pnl_known = True
                    drop_sold(tracked_positions, symbol, int(parts[2]), fill)
                    save_state(state)
                log_daily_trade("sell", symbol, qty, pnl, confirmed=not pending, pnl_known=pnl_known)
        else:
            send_telegram_message(f"❌ *Order Failed* for {symbol}: `{err_message}`")

# Process incoming text message (token/URL or 'login')
@_locked
def handle_text_message(message):
    global broker_client
    chat_id = message["chat"]["id"]
    text = message.get("text", "").strip()
    
    if str(chat_id) != str(TELEGRAM_ADMIN_ID):
        return

    # Bottom menu buttons (read-only); handled first so a tap never counts as a custom quantity
    if handle_menu_button(text):
        return

    # Check if we are waiting for a custom quantity
    state = load_state()
    waiting = state.get("waiting_for_custom_qty")
    if waiting:
        if text.lower() == "cancel":
            del state["waiting_for_custom_qty"]
            save_state(state)
            send_telegram_message("Cancelled quantity update.")
            return
            
        try:
            new_qty = int(text)
            if new_qty <= 0:
                raise ValueError("Quantity must be positive.")
                
            symbol = waiting["symbol"]
            orig_msg_id = waiting["message_id"]
            t1 = waiting["t1"]
            t2 = waiting["t2"]
            sl = waiting["sl"]
            
            # Update the original message's keyboard with the new qty!
            reply_markup = {
                "inline_keyboard": [
                    [
                        {"text": f"🛒 Buy {new_qty} Qty", "callback_data": f"buy:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                        {"text": f"🛑 Sell {new_qty} Qty", "callback_data": f"sell:{symbol}:{new_qty}"}
                    ],
                    [
                        {"text": "➖ 50%", "callback_data": f"qty_half:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                        {"text": "➕ Double", "callback_data": f"qty_double:{symbol}:{new_qty}:{t1:.2f}:{t2:.2f}:{sl:.2f}"},
                        {"text": "✏️ Custom", "callback_data": f"qty_custom:{symbol}:{t1:.2f}:{t2:.2f}:{sl:.2f}"}
                    ]
                ]
            }
            
            # Send edit message reply markup request
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/editMessageReplyMarkup",
                json={
                    "chat_id": chat_id,
                    "message_id": orig_msg_id,
                    "reply_markup": reply_markup
                }
            )
            
            send_telegram_message(f"✅ Quantity for {symbol} updated to **{new_qty}**.")
            
            # Clear waiting state
            del state["waiting_for_custom_qty"]
            save_state(state)
            return
            
        except ValueError:
            send_telegram_message("❌ Invalid quantity. Please send a valid positive number, or send `cancel` to abort.")
            return

    # "/hold x" and "hold x" are the same command
    if text.startswith("/") and text[1:].split()[:1] and text[1:].split()[0].lower() in (
            "setsell", "clearsell", "sells", "hold", "unhold", "holds", "openday", "closeday", "resetday", "days", "login"):
        text = text[1:]

    # Custom sell commands
    if text.split()[:1] and text.split()[0].lower() in ("setsell", "clearsell", "sells"):
        handle_sell_command(text)
        return
    if text.split()[:1] and text.split()[0].lower() in ("hold", "unhold", "holds"):
        handle_hold_command(text)
        return

    if text.split()[:1] and text.split()[0].lower() in ("openday", "closeday", "resetday", "days"):
        send_telegram_message(market_calendar.command(text, datetime.datetime.now(IST).date()))
        return

    # Check if user pasted a token/URL/OTP or typed 'login'
    if broker_client and broker_client.looks_like_login_input(text):
        name = broker_client.name
        send_telegram_message(f"⏳ Verifying login and generating {name} session...")
        access_token = broker_client.verify_request_token_and_login(text)
        if access_token:
            send_telegram_message(f"✅ *{name} Login Successful!* Session is active.")
            save_broker_login(access_token)
        else:
            send_telegram_message(f"❌ *{name} Login Failed*. Ensure the code is fresh and try again or send `login` to start a new login.")
    elif text.lower() == "login":
        trigger_broker_login(force=True)

# Bottom menu buttons. READ-ONLY: none of them places, changes or cancels an order.
MENU_STATUS = "📊 Check Status"
MENU_SUMMARY = "📈 Daily Summary"
MENU_RULES = "🎯 Sell Rules"
MENU_LOGIN = "🔑 Login"
MENU_REPORT = "📒 Score & Report"
MENU_KEYBOARD = {
    "keyboard": [[{"text": MENU_STATUS}, {"text": MENU_SUMMARY}],
                 [{"text": MENU_RULES}, {"text": MENU_LOGIN}],
                 [{"text": MENU_REPORT}]],
    "resize_keyboard": True,
    "is_persistent": True,
}

def status_lines():
    """Plain health check: login, market, last scan, sell rules. Reads only."""
    lines = []
    if broker_client:
        lines.append(f"🔌 {broker_client.name}: " + ("✅ logged in" if broker_client.logged_in else "❌ NOT logged in (tap 🔑 Login)"))
    else:
        lines.append("🔌 Broker: ❌ disabled (check .env)")
    lines.append("🕘 Market: " + ("open" if is_market_hours() else "closed"))
    try:
        with open(HEARTBEAT_FILE) as f:
            last = datetime.datetime.fromisoformat(f.read().strip()).astimezone(IST)
        lines.append(f"🔍 Last good scan: {last.strftime('%b %d, %I:%M %p')} IST")
    except Exception:
        lines.append("🔍 Last good scan: none yet")
    state = load_state()
    today = datetime.datetime.now(IST).strftime('%Y-%m-%d')
    sold_today = [s for s, d in state.get("autosell_sent", {}).items() if d == today]
    lines.append(f"🎯 Auto-sell: {DEFAULT_SELL_PERCENT:.0f}% gain default, {len(state.get('custom_sell', {}))} custom rule(s)")
    lines.append(f"✋ On hold: {', '.join(held_symbols()) or 'nothing'}")
    lines.append(f"💸 Auto-sells sent today: {len(sold_today)}" + (f" ({', '.join(sold_today)})" if sold_today else ""))
    lines.append(f"📌 Tracked buys: {len(state.get('tracked_positions', {}))}")
    return lines

def send_status():
    send_telegram_message("\n".join(["📊 *Bot Status*", ""] + status_lines()), reply_markup=MENU_KEYBOARD)

def send_score_and_report(now=None):
    """Score as a message, then the full report as a file. Reads only. True if the message went out."""
    now = now or datetime.datetime.now(IST)
    lines = trade_diary.rows()
    if not send_telegram_message(trade_diary.score_text(lines, now)):
        return False
    holdings = None
    if broker_client and broker_client.logged_in:
        try:
            holdings = open_rows()
        except Exception as e:
            logger.error(f"Report: could not read holdings: {e}")
    try:
        page = trade_diary.report_html(lines, now, status_lines(), holdings).encode("utf-8")
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument",
                          data={"chat_id": TELEGRAM_ADMIN_ID},
                          files={"document": (f"bot-report-{now:%Y-%m-%d}.html", page, "text/html")}, timeout=30)
        if r.status_code != 200:
            logger.error(f"Report file was not accepted by Telegram: HTTP {r.status_code}")
    except Exception as e:
        logger.error(f"Could not send the report file: {e}")
    return True

def send_weekly_score_if_due(now):
    """Once a week, from Friday 3:45 PM India time (or the weekend, if the bot was down then)."""
    if now.weekday() < 4 or now.time() < datetime.time(15, 45):
        return
    week = "%d-%02d" % now.isocalendar()[:2]
    if load_state().get("last_score_week") == week:
        return
    if send_score_and_report(now):
        with STATE_LOCK:
            state = load_state()
            state["last_score_week"] = week
            save_state(state)

def handle_menu_button(text):
    """Returns True if text was a menu button (or /start, menu). Read-only actions only."""
    if text in ("/start", "/menu") or text.lower() == "menu":
        send_telegram_message("📋 *Menu*\nUse the buttons below. They only show information; they never buy or sell.", reply_markup=MENU_KEYBOARD)
    elif text == MENU_STATUS:
        send_status()
    elif text == MENU_SUMMARY:
        send_daily_summary(load_state(), record=False)
    elif text == MENU_REPORT or text.lower() in ("score", "report"):
        # own thread: menu taps run under the trading lock, and a slow upload must not delay auto-sell
        global report_thread
        report_thread = threading.Thread(target=send_score_and_report, daemon=True)
        report_thread.start()
    elif text == MENU_RULES:
        handle_sell_command("sells")
    elif text == MENU_LOGIN:
        if broker_client:
            trigger_broker_login(force=True)
        else:
            send_telegram_message("❌ Broker is disabled. Check the .env settings.")
    else:
        return False
    return True

# Background Telegram listener thread
def telegram_listener_thread():
    offset = 0
    try:
        r = requests.get(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates?offset=-1&timeout=0")
        if r.status_code == 200:
            res = r.json()
            if res.get("ok") and res.get("result"):
                offset = res["result"][-1]["update_id"] + 1
    except Exception as e:
        logger.error(f"Error initializing Telegram listener offset: {e}")

    logger.info("Telegram listener thread started...")
    
    while True:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
            params = {"offset": offset, "timeout": 10}
            r = requests.get(url, params=params, timeout=15)
            if r.status_code != 200:
                time.sleep(2)
                continue
                
            res = r.json()
            if not res.get("ok"):
                time.sleep(2)
                continue
                
            updates = res.get("result", [])
            for update in updates:
                offset = update["update_id"] + 1
                
                if "callback_query" in update:
                    handle_callback_query(update["callback_query"])
                elif "message" in update:
                    handle_text_message(update["message"])
                    
        except Exception as e:
            logger.error(f"Error in Telegram listener thread: {e}")
            time.sleep(5)

# Background Auto-Sell monitor thread running every 10 seconds during market hours
def autosell_monitor_thread():
    logger.info("Auto-sell monitor thread started...")
    while True:
        try:
            if is_market_hours():
                check_and_autosell_holdings()
            time.sleep(10)
        except Exception as e:
            logger.error(f"Error in auto-sell monitor thread: {e}")
            time.sleep(10)

def main():
    # Ensure single instance using a local socket lock
    import socket
    try:
        global _lock_socket
        _lock_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        _lock_socket.bind(('127.0.0.1', 48262))  # 48261 is used by the Fortress bot on the shared server
    except socket.error:
        logger.warning("Another instance of MACD Crossover Scanner Bot is already running. Exiting.")
        sys.exit(0)

    logger.info("Initializing MACD Crossover Scanning Bot...")
    
    # Load state file first
    state = load_state()
    
    # Pick the broker named in .env (BROKER=mstock or zerodha) and start the Telegram listener thread
    global broker_client
    broker_error = None
    try:
        broker_client = make_broker()
    except ValueError as e:
        broker_error = str(e)
        logger.error(f"Broker setting is wrong: {broker_error}")

    if broker_client:
        logger.info(f"Initializing {broker_client.name} client...")
        broker_client.initialize_client()
        
        # Start Telegram Listener Thread
        listener = threading.Thread(target=telegram_listener_thread, daemon=True)
        listener.start()
        
        # Start Auto-Sell Checker Thread
        autosell_thread = threading.Thread(target=autosell_monitor_thread, daemon=True)
        autosell_thread.start()
        
        # Send Bot Start Notification
        send_telegram_message("🤖 *MACD Crossover Scanner Bot Started Online*", reply_markup=MENU_KEYBOARD)
        
        # Check if we have a saved token in state
        saved_token = state.get("broker_access_token")
        session_restored = False
        if saved_token:
            logger.info(f"Found saved {broker_client.name} access token. Verifying session...")
            broker_client.restore_session(saved_token)
            if broker_client.validate_session():
                logger.info(f"{broker_client.name} session successfully restored from saved token!")
                send_telegram_message(f"✅ *{broker_client.name} Session Restored*: Connected successfully.")
                session_restored = True
            else:
                logger.warning(f"Saved {broker_client.name} access token is invalid or expired.")

        if not session_restored:
            # Trigger login to request token
            trigger_broker_login(force=False)
    else:
        why = f"broker setting is wrong: {broker_error}" if broker_error else "broker credentials incomplete"
        logger.warning(f"Order placement is disabled: {why}.")
        send_telegram_message(f"🤖 *MACD Crossover Scanner Bot Started Online* (Broker Disabled: {why})")
    
    warned_day = ""
    while True:
        try:
            now = datetime.datetime.now(IST)
            today_str = now.strftime('%Y-%m-%d')
            
            warning = market_calendar.coverage_warning(now.date())
            if warning and warned_day != today_str:
                send_telegram_message(warning)
                warned_day = today_str

            daily_login_if_due(now)

            # Daily Summary after the close, on trading days only
            if summary_due(now):
                state = load_state()
                if state.get("last_summary_date") != today_str:
                    logger.info("Triggering Daily Summary report...")
                    send_daily_summary(state)

            send_weekly_score_if_due(now)
            
            if is_market_hours():
                logger.info("Market is open. Running scan cycle...")
                state = load_state()
                run_scan_cycle(state)
                # Sleep for 5 minutes (300 seconds) before the next scan cycle
                logger.info("Scan completed. Sleeping for 5 minutes...")
                time.sleep(300)
            else:
                # Calculate sleep duration to keep logs clean - check every 1 minute
                logger.debug("Market is closed. Idle monitoring...")
                time.sleep(60)
        except KeyboardInterrupt:
            logger.info("Bot manually terminated by user.")
            send_telegram_message("🛑 *MACD Crossover Scanner Bot Stopped*")
            break
        except Exception as e:
            logger.error(f"Error in main loop: {e}")
            send_telegram_message(f"⚠️ *Error in MACD Scanner Bot*: `{e}`")
            time.sleep(60) # wait before retry

if __name__ == "__main__":
    main()
