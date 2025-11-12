from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


# --- Connection / runtime ---

@dataclass
class ConnectionConfig:
    base_url: str = "https://hft-simulator.fr"
    maker_token: Optional[str] = None
    # Legacy single taker token (if provided, used for both buy/sell)
    taker_token: Optional[str] = None
    # Preferred: separate taker tokens per side to avoid self-trade prevention
    taker_token_buy: Optional[str] = None
    taker_token_sell: Optional[str] = None
    # New: per-entity tokens for full separation
    hawkes_buy_token: Optional[str] = None
    hawkes_sell_token: Optional[str] = None
    hawkes_buy_tokens: List[str] = field(default_factory=list)
    hawkes_sell_tokens: List[str] = field(default_factory=list)
    agent_tokens: List[str] = field(default_factory=list)
    symbol: str = "AAPL"
    connect_md: bool = True  # try to stream MD; fallback to polling if disabled


@dataclass
class RuntimeConfig:
    seed: int = 42
    steps: int = 10_000  # number of discrete steps to run
    dt_sec: float = 0.1  # duration of a single step (seconds)
    metrics_interval_sec: float = 1.0  # print summary every N seconds
    global_tps_limit: float = 1.0  # soft global orders/sec limiter
    initial_mid: float = 100.0  # fallback midpoint if book is empty
    tick_size: float = 1  # price increment
    # Optional: follow Yahoo Finance reference price
    yfinance: bool = False
    yf_poll_min_sec: float = 60.0
    yf_poll_max_sec: float = 120.0
    yf_convergence_sec: float = 15.0  # seconds to converge to new reference
    yf_anchor_levels: List[int] = field(default_factory=lambda: [0, 1, 2, 3, 5])
    yf_anchor_size: int = 3
    yf_spread_min_ticks: int = 2
    yf_spread_max_ticks: int = 10
    yf_spread_bias_ticks: int = 1
    yf_spread_jitter_ticks: int = 1
    # Agents control
    agents_start_delay_sec: float = 5.0
    agent_decision_interval_sec: float = 0.5
    # Cancellations
    cancel_prob_per_sec: float = 0.15
    cancel_max_per_step: int = 2


# --- Hawkes base process ---

@dataclass
class HawkesConfig:
    # lambda_t = mu + sum(alpha * exp(-beta * (t - t_i)))
    mu: float = 0.5  # baseline intensity (orders/sec)
    alpha: float = 0.8  # self-excitation jump per arrival
    beta: float = 1.5  # decay rate (1/sec)
    buy_prob: float = 0.5  # probability of buy vs sell
    size_min: int = 1
    size_max: int = 3
    tif: str = "IOC"
    buy_agents: int = 3
    sell_agents: int = 3


# --- Agent configurations ---

@dataclass
class MarketMakerConfig:
    count: int = 6
    base_size: int = 5
    base_spread_ticks: int = 1
    max_spread_ticks: int = 3
    inv_limit: int = 200
    k_inv: float = 0.005  # inventory sensitivity (spread leaning)


@dataclass
class MeanReverterConfig:
    count: int = 4
    window: int = 30
    threshold_ticks: int = 2
    max_size: int = 4
    aggressiveness: float = 0.6  # scales with deviation magnitude


@dataclass
class LiquidityProviderConfig:
    count: int = 3
    size: int = 3
    levels: List[int] = field(default_factory=lambda: [1, 2])  # ticks from mid


@dataclass
class InformedTraderConfig:
    count: int = 3
    signal_drift_per_s: float = 0.0
    signal_vol_per_s: float = 0.5
    size: int = 2
    aggressiveness: float = 1.0  # executes near-touch aggressively

@dataclass
class AgentsConfig:
    makers: MarketMakerConfig = field(default_factory=MarketMakerConfig)
    mean_reverters: MeanReverterConfig = field(default_factory=MeanReverterConfig)
    liquidity_providers: LiquidityProviderConfig = field(default_factory=LiquidityProviderConfig)
    informed: InformedTraderConfig = field(default_factory=InformedTraderConfig)


@dataclass
class SimulatorConfig:
    conn: ConnectionConfig = field(default_factory=ConnectionConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    hawkes: HawkesConfig = field(default_factory=HawkesConfig)
    agents: AgentsConfig = field(default_factory=AgentsConfig)
