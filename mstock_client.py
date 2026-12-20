"""
mStock (Mirae Asset MAPS) Type A broker client.
API docs: https://tradingapi.miraeassetmaps.in/docs/v1/typeA/User/

Every API detail (base URL, version, product, symbol suffix ...) is read from .env, see MstockConfig.from_env.
The public methods match zerodha_client.ZerodhaClient, so the bot does not care which broker is behind it.
"""
import csv
import io
import logging
import time
from dataclasses import dataclass

import requests

logger = logging.getLogger("MstockClient")

SCRIPT_MASTER_RETRY_SECONDS = 300   # after a failed download, wait this long before trying again
UNCERTAIN_PREFIX = "UNCERTAIN:"      # an order result that starts with this may have been placed; never auto-retry it


class MstockError(Exception):
    """The API refused the request or could not be reached."""


class MstockAuthError(MstockError):
    """Token or API key rejected: logging in again is needed."""


class MstockReplyError(MstockError):
    """mStock answered, but not with JSON we can read: we cannot tell what it did with the request."""


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class MstockConfig:
    api_key: str
    username: str = ""
    password: str = ""
    auth_mode: str = "otp"                      # otp | totp
    base_url: str = "https://api.miraeassetmaps.in/openapi/typea"
    api_version: str = "1"
    checksum: str = "L"
    product: str = "CNC"
    variety: str = "regular"
    symbol_suffix: str = "-EQ"
    timeout: float = 15.0

    @classmethod
    def from_env(cls, env):
        """Build the config from environment values. None if the login details are incomplete."""
        def get(name, default):
            value = (env.get(name) or "").strip()
            return value if value else default

        auth_mode = get("MSTOCK_AUTH_MODE", "otp").lower()
        if auth_mode not in ("otp", "totp"):
            raise ValueError(f"MSTOCK_AUTH_MODE must be 'otp' or 'totp', got {auth_mode!r}")
        try:
            timeout = float(get("MSTOCK_TIMEOUT", "15"))
        except ValueError:
            raise ValueError("MSTOCK_TIMEOUT must be a number of seconds")

        api_key = get("MSTOCK_API_KEY", "")
        username = get("MSTOCK_USERNAME", "")
        password = get("MSTOCK_PASSWORD", "")
        if not api_key or (auth_mode == "otp" and not (username and password)):
            return None
        # a blank suffix is a valid choice, so read it raw
        suffix = env.get("MSTOCK_SYMBOL_SUFFIX")
        return cls(
            api_key=api_key, username=username, password=password, auth_mode=auth_mode,
            base_url=get("MSTOCK_BASE_URL", cls.base_url).rstrip("/"),
            api_version=get("MSTOCK_API_VERSION", cls.api_version),
            checksum=get("MSTOCK_CHECKSUM", cls.checksum),
            product=get("MSTOCK_PRODUCT", cls.product).upper(),
            variety=get("MSTOCK_ORDER_VARIETY", cls.variety).lower(),
            symbol_suffix=cls.symbol_suffix if suffix is None else suffix.strip(),
            timeout=timeout,
        )


class MstockClient:
    name = "mStock"

    def __init__(self, config, http=requests):
        self.cfg = config
        self.http = http
        self.access_token = None
        self.logged_in = False
        self._tickers = None            # instrument_token -> NSE ticker, loaded on first use
        self._tickers_failed_at = None
        self.awaiting_code = False      # True after a login prompt, until the code is accepted

    # ---- plumbing -------------------------------------------------------------------------
    def _send(self, method, path, data=None, auth=True):
        headers = {"X-Mirae-Version": self.cfg.api_version}
        if auth:
            headers["Authorization"] = f"token {self.cfg.api_key}:{self.access_token}"
        return self.http.request(method, self.cfg.base_url + path, headers=headers, data=data, timeout=self.cfg.timeout)

    @staticmethod
    def _raise_for_error(body, http_status):
        message = (body.get("message") if isinstance(body, dict) else None) or f"HTTP {http_status}"
        kind = body.get("error_type") if isinstance(body, dict) else None
        if http_status in (401, 403) or kind in ("TokenException", "APIKeyException"):
            raise MstockAuthError(message)
        raise MstockError(message)

    def _call(self, method, path, data=None, auth=True):
        """Return the 'data' part of a successful reply. The API can answer HTTP 200 with status=error."""
        resp = self._send(method, path, data, auth)
        try:
            body = resp.json()
        except ValueError:
            raise MstockReplyError(f"Reply was not JSON (HTTP {resp.status_code})")
        if isinstance(body, dict) and body.get("status") == "success":
            return body.get("data")
        self._raise_for_error(body, resp.status_code)

    # ---- login ----------------------------------------------------------------------------
    def initialize_client(self):
        return True

    def login_prompt(self):
        """Start a login and return the Telegram text that asks for the code, or None if it failed."""
        if self.cfg.auth_mode == "totp":
            self.awaiting_code = True
            return ("🔑 *mStock Login Required*\n\n"
                    "Open your authenticator app and reply here with the current *6-digit TOTP code*.")
        try:
            self._call("POST", "/connect/login", {"username": self.cfg.username, "password": self.cfg.password}, auth=False)
        except Exception as e:
            logger.error(f"mStock login request failed: {e}")
            return None
        self.awaiting_code = True
        return ("🔑 *mStock Login Required*\n\n"
                "An OTP was sent to your registered mobile number.\n"
                "👉 Reply here with the *OTP*.")

    def looks_like_login_input(self, text):
        """A stray number is not an OTP while we are logged in and no login was asked for."""
        return text.isdigit() and 4 <= len(text) <= 8 and (not self.logged_in or self.awaiting_code)

    def verify_request_token_and_login(self, text):
        """Swap the OTP (or TOTP) for a session token. Returns the token, or None."""
        code = text.strip()
        try:
            if self.cfg.auth_mode == "totp":
                data = self._call("POST", "/session/verifytotp", {"api_key": self.cfg.api_key, "totp": code}, auth=False)
            else:
                data = self._call("POST", "/session/token",
                                  {"api_key": self.cfg.api_key, "request_token": code, "checksum": self.cfg.checksum}, auth=False)
        except Exception as e:
            logger.error(f"mStock session request failed: {e}")
            return None
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            logger.error("access_token missing in mStock session reply.")
            return None
        self.access_token = token
        self.logged_in = True
        self.awaiting_code = False
        self._tickers = None
        logger.info("Successfully authenticated with mStock.")
        return token

    def restore_session(self, token):
        self.access_token = token

    def validate_session(self):
        if not self.access_token:
            self.logged_in = False
            return False
        try:
            self._call("GET", "/user/fundsummary")
            self.logged_in = True
        except MstockAuthError as e:
            logger.warning(f"mStock session expired: {e}")
            self.logged_in = False
        except Exception as e:
            logger.warning(f"Session check failed, keeping current state: {e}")   # network hiccup
        return self.logged_in

    # ---- orders ---------------------------------------------------------------------------
    def _plain(self, symbol):
        symbol = symbol.strip().upper()
        suffix = self.cfg.symbol_suffix.upper()
        if suffix and symbol.endswith(suffix):
            symbol = symbol[:-len(suffix)]
        elif symbol.endswith("-EQ"):
            symbol = symbol[:-3]
        return symbol

    def place_order(self, symbol, exchange, qty, side):
        """Market order, product from .env (CNC by default)."""
        if not self.logged_in:
            return False, "mStock client is not logged in."
        side = side.upper()
        if side not in ("BUY", "SELL"):
            return False, f"Unknown order side {side!r}."
        if int(qty) <= 0:
            return False, "Quantity must be positive."
        order = {
            "tradingsymbol": self._plain(symbol) + self.cfg.symbol_suffix,
            "exchange": exchange.upper(),
            "transaction_type": side,
            "order_type": "MARKET",
            "quantity": str(int(qty)),
            "product": self.cfg.product,
            "validity": "DAY",
            "price": "0",
        }
        try:
            logger.info(f"Placing {side} order for {order['quantity']} of {order['tradingsymbol']} on {order['exchange']}...")
            data = self._call("POST", f"/orders/{self.cfg.variety}", order)
            order_id = data.get("order_id") if isinstance(data, dict) else None
            if not order_id:
                return False, "mStock accepted the call but sent no order_id."
            logger.info(f"Order placed. Order ID: {order_id}")
            return True, f"Success: Order ID {order_id}"
        except (OSError, MstockReplyError) as e:
            # Timeout, dropped connection or garbled reply: the order may or may not have been placed.
            logger.error(f"mStock gave no clear answer to the order: {e}")
            return False, (f"{UNCERTAIN_PREFIX} no clear answer from mStock ({e}). The order may have gone through. "
                           "Check your mStock app before trying again.")
        except Exception as e:
            logger.error(f"Exception during mStock order placement: {e}")
            return False, str(e)

    # ---- portfolio (same shape the bot already reads from Zerodha) ---------------------------
    def _load_tickers(self):
        """Holdings name companies in full; the script master maps instrument_token to the NSE ticker."""
        if self._tickers is not None:
            return self._tickers
        if self._tickers_failed_at and time.monotonic() - self._tickers_failed_at < SCRIPT_MASTER_RETRY_SECONDS:
            return {}
        try:
            resp = self._send("GET", "/instruments/scriptmaster")
            text = resp.text or ""
            if resp.status_code != 200 or text.lstrip().startswith("{"):
                raise MstockError(f"script master refused (HTTP {resp.status_code})")
            tickers = {}
            for row in csv.DictReader(io.StringIO(text)):
                if row.get("exchange") == "NSE" and row.get("instrument_token", "").isdigit():
                    tickers[int(row["instrument_token"])] = row["tradingsymbol"].strip().upper()
            if not tickers:
                raise MstockError("script master had no NSE rows")
            self._tickers = tickers
            return tickers
        except Exception as e:
            logger.error(f"Could not load the mStock script master: {e}")
            self._tickers_failed_at = time.monotonic()
            return {}

    @staticmethod
    def _profit(quantity, average, last):
        """Profit worked out here, because the API's own pnl fields come back as 0. 0 when a price is missing."""
        if quantity <= 0 or average <= 0 or last <= 0:
            return 0.0
        return round((last - average) * quantity, 2)

    def holdings(self):
        out = []
        for h in self._call("GET", "/portfolio/holdings") or []:
            qty = int(_num(h.get("quantity")))
            if qty <= 0:
                continue
            ticker = self._load_tickers().get(int(_num(h.get("instrument_token"), -1)))
            if not ticker:
                logger.warning(f"Skipping holding {h.get('tradingsymbol')!r}: cannot find its NSE ticker.")
                continue
            average, last = _num(h.get("average_price")), _num(h.get("last_price"))
            out.append({"tradingsymbol": ticker, "quantity": qty, "last_price": last,
                        "pnl": self._profit(qty, average, last)})
        return out

    def positions(self):
        net = []
        for p in ((self._call("GET", "/portfolio/positions") or {}).get("net")) or []:
            qty = int(_num(p.get("quantity")))
            average, last = _num(p.get("average_price")), _num(p.get("last_price"))
            net.append({"tradingsymbol": self._plain(p.get("tradingsymbol") or ""),
                        "exchange": p.get("exchange") or "NSE",
                        "product": p.get("product") or "CNC",   # API leaves it blank for delivery; this bot only trades CNC
                        "quantity": qty, "last_price": last,
                        "unrealised": self._profit(qty, average, last)})
        return {"net": net}
