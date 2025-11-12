from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
import os


@dataclass
class ConnCfg:
    base_url: str = os.environ.get("HFT_BASE_URL", "http://hft-simulator.fr")
    symbol: str = os.environ.get("HFT_SYMBOL", "AAPL")
    token_maker: Optional[str] = os.environ.get("HFT_TOKEN_MAKER")
    token_taker_buy: Optional[str] = os.environ.get("HFT_TOKEN_TAKER_BUY")
    token_taker_sell: Optional[str] = os.environ.get("HFT_TOKEN_TAKER_SELL")


@dataclass
class YFCfg:
    enabled: bool = True
    refresh_min_sec: float = 60.0
    refresh_max_sec: float = 120.0
    lookback_minutes: int = 120
    min_vol_annual: float = 0.05
    max_vol_annual: float = 1.00


@dataclass
class GenCfg:
    # Timing
    seed: int = 42
    dt: float = 0.25
    kappa: float = 0.15
    tick: float = 0.01
    # Order rate limiting
    global_tps: float = 25.0
    # Spread control
    phi: float = 0.40
    phi_min: float = 0.25
    phi_max: float = 0.60
    # Sizes
    size_mean: float = 1.5
    size_fill_mean: float = 1.2
    size_min: float = 0.1
    size_max: float = 5.0
    # TTL
    ttl_mean: float = 5.0
    # Self-trade intensity
    lambda0: float = 0.4
    lambda_k: float = 0.05
    c_vol: float = 0.3
    # Control & telemetry cadence
    control_sec: float = 3.0
    telemetry_sec: float = 5.0
    # Passive churn
    churn_prob_per_s: float = 0.02
    # Depth quoting & budgets
    depth_levels: int = 3
    depth_decay: float = 0.6
    per_level_target: int = 2
    max_creations_per_step: int = 20
    max_cancels_per_step: int = 25
    # Volatility shaping (2% daily target)
    vol_multiplier: float = 1.0
    target_daily_vol: Optional[float] = 0.02
    target_annual_vol: Optional[float] = None
    vol_smoothing: float = 1.0
    # Vol stress handling
    widen_jump_threshold: float = 0.25
    widen_factor: float = 1.3


@dataclass
class RunCfg:
    runtime_sec: float = 0.0  # 0 = run indefinitely


@dataclass
class Config:
    conn: ConnCfg = field(default_factory=ConnCfg)
    yf: YFCfg = field(default_factory=YFCfg)
    gen: GenCfg = field(default_factory=GenCfg)
    run: RunCfg = field(default_factory=RunCfg)


# Default configuration used by the generator if imported
CONFIG = Config()

