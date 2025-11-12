from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
from typing import Optional

from .config import SimulatorConfig
from .manager import OrderFlowManager


def load_config_from_path(path: Optional[str]) -> SimulatorConfig:
    if not path:
        return SimulatorConfig()
    spec = importlib.util.spec_from_file_location("ofm_user_config", os.path.abspath(path))
    if not spec or not spec.loader:
        raise RuntimeError(f"Cannot load config from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    # If module exposes `CONFIG`, use it; else try to build from module attributes.
    if hasattr(mod, "CONFIG"):
        return getattr(mod, "CONFIG")
    # Fallback: construct and override select fields if present.
    cfg = SimulatorConfig()
    if hasattr(mod, "ConnectionConfig"):
        cfg.conn = getattr(mod, "ConnectionConfig")  # type: ignore[assignment]
    if hasattr(mod, "RuntimeConfig"):
        cfg.runtime = getattr(mod, "RuntimeConfig")  # type: ignore[assignment]
    if hasattr(mod, "HawkesConfig"):
        cfg.hawkes = getattr(mod, "HawkesConfig")  # type: ignore[assignment]
    if hasattr(mod, "AgentsConfig"):
        cfg.agents = getattr(mod, "AgentsConfig")  # type: ignore[assignment]
    return cfg


def main() -> None:
    ap = argparse.ArgumentParser(description="Order Flow Manager (Market Microstructure Simulator)")
    ap.add_argument("--base-url", default=os.environ.get("HFT_BASE_URL", "https://hft-simulator.fr"))
    ap.add_argument("--symbol", default=os.environ.get("HFT_DEMO_SYM", "AAPL"))
    ap.add_argument("--maker-token", default=os.environ.get("HFT_SERVER_TOKEN"))
    ap.add_argument("--taker-token", default=os.environ.get("HFT_TAKER_TOKEN"))
    ap.add_argument("--taker-token-buy", default=os.environ.get("HFT_TAKER_TOKEN_BUY"))
    ap.add_argument("--taker-token-sell", default=os.environ.get("HFT_TAKER_TOKEN_SELL"))
    ap.add_argument("--hawkes-buy-token", default=os.environ.get("HFT_HAWKES_BUY_TOKEN"))
    ap.add_argument("--hawkes-sell-token", default=os.environ.get("HFT_HAWKES_SELL_TOKEN"))
    ap.add_argument("--agent-tokens", default=os.environ.get("HFT_AGENT_TOKENS"), help="Comma-separated tokens, one per agent")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--dt", type=float, default=None)
    ap.add_argument("--tps", type=float, default=None, help="Global orders/sec limiter")
    ap.add_argument("--config", default=None, help="Path to Python config module (optional)")
    ap.add_argument("--yfinance", action="store_true", help="Follow Yahoo Finance price for the symbol")
    ap.add_argument("--yf-convergence", type=float, default=None, help="Seconds to converge after new Yahoo update (10-20s suggested)")
    ap.add_argument("--yf-poll-min", type=float, default=None, help="Min seconds between Yahoo polls (default 60)")
    ap.add_argument("--yf-poll-max", type=float, default=None, help="Max seconds between Yahoo polls (default 120)")
    # Optional: override counts for many agents
    ap.add_argument("--makers", type=int, default=None)
    ap.add_argument("--mean-reverters", type=int, default=None)
    ap.add_argument("--liquidity-providers", type=int, default=None)
    ap.add_argument("--informed", type=int, default=None)
    ap.add_argument("--hawkes-buy-agents", type=int, default=None)
    ap.add_argument("--hawkes-sell-agents", type=int, default=None)
    args = ap.parse_args()

    cfg = load_config_from_path(args.config)
    # CLI overrides
    cfg.conn.base_url = args.base_url or cfg.conn.base_url
    cfg.conn.symbol = args.symbol or cfg.conn.symbol
    cfg.conn.maker_token = args.maker_token or cfg.conn.maker_token
    # Allow side-specific override; fall back to legacy taker token if only that is provided
    cfg.conn.taker_token = args.taker_token or cfg.conn.taker_token
    cfg.conn.taker_token_buy = args.taker_token_buy or cfg.conn.taker_token_buy or cfg.conn.taker_token
    cfg.conn.taker_token_sell = args.taker_token_sell or cfg.conn.taker_token_sell or cfg.conn.taker_token
    cfg.conn.hawkes_buy_token = args.hawkes_buy_token or cfg.conn.hawkes_buy_token
    cfg.conn.hawkes_sell_token = args.hawkes_sell_token or cfg.conn.hawkes_sell_token
    if args.agent_tokens:
        cfg.conn.agent_tokens = [t.strip() for t in args.agent_tokens.split(',') if t.strip()]
    # Optional lists of tokens for Hawkes buyers/sellers
    hb_tokens = os.environ.get("HFT_HAWKES_BUY_TOKENS") if not args.hawkes_buy_token else None
    hs_tokens = os.environ.get("HFT_HAWKES_SELL_TOKENS") if not args.hawkes_sell_token else None
    # CLI takes precedence if provided as comma-separated lists
    ap_hb = os.environ.get("HFT_HAWKES_BUY_TOKENS")
    ap_hs = os.environ.get("HFT_HAWKES_SELL_TOKENS")
    if ap_hb:
        cfg.conn.hawkes_buy_tokens = [t.strip() for t in ap_hb.split(',') if t.strip()]
    if ap_hs:
        cfg.conn.hawkes_sell_tokens = [t.strip() for t in ap_hs.split(',') if t.strip()]
    # If single token flags are present, include them at the front of the list
    if cfg.conn.hawkes_buy_token:
        cfg.conn.hawkes_buy_tokens = [cfg.conn.hawkes_buy_token] + cfg.conn.hawkes_buy_tokens
    if cfg.conn.hawkes_sell_token:
        cfg.conn.hawkes_sell_tokens = [cfg.conn.hawkes_sell_token] + cfg.conn.hawkes_sell_tokens
    if args.steps is not None:
        cfg.runtime.steps = args.steps
    if args.dt is not None:
        cfg.runtime.dt_sec = args.dt
    if args.tps is not None:
        cfg.runtime.global_tps_limit = args.tps
    # YFinance options
    if args.yfinance:
        cfg.runtime.yfinance = True
    if args.yf_convergence is not None:
        cfg.runtime.yf_convergence_sec = max(1.0, args.yf_convergence)
    if args.yf_poll_min is not None:
        cfg.runtime.yf_poll_min_sec = max(10.0, args.yf_poll_min)
    if args.yf_poll_max is not None:
        cfg.runtime.yf_poll_max_sec = max(cfg.runtime.yf_poll_min_sec, args.yf_poll_max)
    # Counts overrides
    if args.makers is not None:
        cfg.agents.makers.count = max(0, args.makers)
    if args.mean_reverters is not None:
        cfg.agents.mean_reverters.count = max(0, args.mean_reverters)
    if args.liquidity_providers is not None:
        cfg.agents.liquidity_providers.count = max(0, args.liquidity_providers)
    if args.informed is not None:
        cfg.agents.informed.count = max(0, args.informed)
    if args.hawkes_buy_agents is not None:
        cfg.hawkes.buy_agents = max(1, args.hawkes_buy_agents)
    if args.hawkes_sell_agents is not None:
        cfg.hawkes.sell_agents = max(1, args.hawkes_sell_agents)

    mgr = OrderFlowManager(cfg)
    asyncio.run(mgr.run())


if __name__ == "__main__":
    main()
