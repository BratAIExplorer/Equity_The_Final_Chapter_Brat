"""Picks the broker named by BROKER in .env: 'mstock' (default) or 'zerodha'."""
import os


def make_broker(env=None):
    """Return a broker client, or None when its login details are incomplete. Raises ValueError on a bad setting."""
    env = os.environ if env is None else env
    choice = (env.get("BROKER") or "mstock").strip().lower()
    if choice == "mstock":
        from mstock_client import MstockClient, MstockConfig
        config = MstockConfig.from_env(env)
        return MstockClient(config) if config else None
    if choice == "zerodha":
        from zerodha_client import ZerodhaClient   # imported here so mStock users do not need kiteconnect
        keys = [env.get(k) for k in ("ZERODHA_API_KEY", "ZERODHA_API_SECRET", "ZERODHA_CLIENT_ID")]
        return ZerodhaClient(*keys) if all(keys) else None
    raise ValueError(f"BROKER must be 'mstock' or 'zerodha', got {choice!r}")
