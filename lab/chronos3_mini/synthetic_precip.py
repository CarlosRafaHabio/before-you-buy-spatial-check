"""Synthetic daily precipitation series (mm/day) for Chronos-3 Mini laboratory tests.

SYNTHETIC DATA ONLY. No real meteorological data is read or produced.

Generator: first-order two-state Markov chain for occurrence (Richardson-type weather generator) with
gamma-distributed wet-day amounts and an annual cycle in both the wet-day probabilities and the mean intensity.
Values are reported at 0.1 mm resolution (so they are NOT integer-valued; see scenario ``integer_mm`` for that case).

Each scenario returns contexts of ``context_days`` and the following ``future_days`` (kept for later evaluation
harness checks only; they are synthetic and say nothing about real forecast skill).
"""

from __future__ import annotations

import numpy as np

SCENARIOS = (
    "wet_season",      # high wet-day frequency, moderate intensity
    "dry_season",      # rare, light rain
    "seasonal_window", # windows drawn from a 3-year annual cycle (variable regime)
    "extreme_recent",  # wet regime with a >=120 mm day in the last 3 days of context
    "all_zero",        # 28 dry days
    "single_spike",    # dry except one isolated heavy day
    "nan_gaps",        # wet regime with missing days (sensor gaps)
    "integer_mm",      # rounded to whole mm (triggers snap_integers in the pipeline)
)


def _markov_gamma(rng: np.random.Generator, n_days: int, doy0: int, p01_mean: float, p11_mean: float,
                  mean_mm: float, shape: float = 0.75, amp: float = 0.5) -> np.ndarray:
    """Daily rain with annual cycle: p01 = P(wet | dry), p11 = P(wet | wet), gamma amounts."""
    out = np.zeros(n_days)
    wet = rng.random() < p01_mean
    for i in range(n_days):
        season = np.cos(2 * np.pi * ((doy0 + i) % 365) / 365.0)  # +1 at day 0 (southern-hemisphere summer peak)
        p01 = np.clip(p01_mean * (1 + amp * season), 0.01, 0.95)
        p11 = np.clip(p11_mean * (1 + 0.5 * amp * season), 0.05, 0.98)
        wet = rng.random() < (p11 if wet else p01)
        if wet:
            mu = mean_mm * (1 + amp * season)
            out[i] = rng.gamma(shape, mu / shape)
    return np.round(out, 1)


def make_scenario(name: str, n_series: int, context_days: int = 28, future_days: int = 7,
                  seed: int = 20261207) -> dict:
    """Returns {"context": float64 (n_series, context_days), "future": (n_series, future_days), "meta": {...}}."""
    if name not in SCENARIOS:
        raise ValueError(f"unknown scenario {name!r}; choose from {SCENARIOS}")
    rng = np.random.default_rng([seed, SCENARIOS.index(name)])
    total = context_days + future_days
    rows = []
    for _ in range(n_series):
        if name == "wet_season":
            x = _markov_gamma(rng, total, 0, p01_mean=0.45, p11_mean=0.7, mean_mm=12.0, amp=0.0)
        elif name == "dry_season":
            x = _markov_gamma(rng, total, 0, p01_mean=0.06, p11_mean=0.25, mean_mm=4.0, amp=0.0)
        elif name == "seasonal_window":
            series = _markov_gamma(rng, 3 * 365, 0, p01_mean=0.25, p11_mean=0.6, mean_mm=9.0, amp=0.8)
            start = int(rng.integers(0, len(series) - total))
            x = series[start:start + total]
        elif name == "extreme_recent":
            x = _markov_gamma(rng, total, 0, p01_mean=0.4, p11_mean=0.65, mean_mm=10.0, amp=0.0)
            x[context_days - 1 - int(rng.integers(0, 3))] = np.round(rng.uniform(120, 220), 1)
        elif name == "all_zero":
            x = np.zeros(total)
        elif name == "single_spike":
            x = np.zeros(total)
            x[int(rng.integers(0, context_days))] = np.round(rng.uniform(40, 110), 1)
        elif name == "nan_gaps":
            x = _markov_gamma(rng, total, 0, p01_mean=0.4, p11_mean=0.65, mean_mm=10.0, amp=0.0)
            gaps = rng.choice(context_days, size=int(rng.integers(2, 7)), replace=False)
            x[gaps] = np.nan
        elif name == "integer_mm":
            x = np.round(_markov_gamma(rng, total, 0, p01_mean=0.4, p11_mean=0.65, mean_mm=10.0, amp=0.0))
        rows.append(x)
    arr = np.stack(rows)
    return {
        "context": arr[:, :context_days].copy(),
        "future": arr[:, context_days:].copy(),
        "meta": {"scenario": name, "n_series": n_series, "context_days": context_days,
                 "future_days": future_days, "seed": seed, "units": "mm/day", "synthetic": True},
    }


def describe(context: np.ndarray) -> dict:
    """Summary stats of a context batch (for logs)."""
    c = context
    return {
        "frac_zero": float(np.mean(c[np.isfinite(c)] == 0)) if np.isfinite(c).any() else None,
        "frac_nan": float(np.mean(np.isnan(c))),
        "mean_mm": float(np.nanmean(c)) if np.isfinite(c).any() else None,
        "max_mm": float(np.nanmax(c)) if np.isfinite(c).any() else None,
        "integer_valued": bool(np.all(np.nan_to_num(c) == np.round(np.nan_to_num(c)))),
    }


if __name__ == "__main__":
    for s in SCENARIOS:
        d = make_scenario(s, 4)
        print(s, d["context"].shape, describe(d["context"]))
