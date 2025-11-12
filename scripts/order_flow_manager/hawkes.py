from __future__ import annotations

import math
import random
from dataclasses import dataclass


@dataclass
class HawkesState:
    lam: float  # current intensity (orders/sec)


def init_hawkes(mu: float) -> HawkesState:
    return HawkesState(lam=mu)


def step_hawkes(state: HawkesState, dt: float, mu: float, alpha: float, beta: float) -> tuple[HawkesState, int]:
    """Advance Hawkes intensity and sample number of arrivals in [t, t+dt].

    Simple thinning approximation: use a Poisson with rate state.lam * dt.
    After each arrival, intensity jumps by alpha; between arrivals, it decays
    exponentially toward mu with rate beta.
    """
    # Expected arrivals in dt
    lam = max(0.0, state.lam)
    expected = lam * dt

    # Sample arrivals from Poisson(expected)
    # For small lambda, use Bernoulli approximation for speed
    if expected < 0.1:
        k = 1 if random.random() < expected else 0
    else:
        # Knuth's algorithm for Poisson
        L = math.exp(-expected)
        p = 1.0
        k = 0
        while p > L:
            k += 1
            p *= random.random()
        k -= 1

    # Decay toward mu over dt
    decayed = mu + (state.lam - mu) * math.exp(-beta * dt)
    lam_new = decayed + k * alpha

    return HawkesState(lam=lam_new), k
