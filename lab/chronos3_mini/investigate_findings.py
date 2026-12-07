"""Follow-up of run_chronos3_tests.py: magnitudes, by quantile level, of the anomalies the battery flagged.

SYNTHETIC DATA ONLY. Usage: python -I investigate_findings.py --model DIR --out DIR
Writes OUT/investigation.json and prints a readable digest.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_chronos3_tests import ATOL, HORIZONS, RAW, aggregate, perstep  # noqa: E402
from synthetic_precip import SCENARIOS, make_scenario  # noqa: E402

SHOW = (0.001, 0.01, 0.1, 0.5, 0.9, 0.99, 0.999)
CENTRAL = (0.05, 0.95)  # "central" band of levels for operational relevance


def lv(pipe) -> np.ndarray:
    return np.array(pipe.quantiles)


def at(q: np.ndarray, levels: np.ndarray, show=SHOW) -> dict:
    return {str(s): round(float(q[..., int(np.argmin(np.abs(levels - s)))].max()), 3) for s in show}


def by_band(diff: np.ndarray, levels: np.ndarray) -> dict:
    """diff (..., L): max |diff| over everything, over the central band and at the median."""
    c = (levels >= CENTRAL[0]) & (levels <= CENTRAL[1])
    return {"max_all": round(float(np.abs(diff).max()), 3),
            "max_central_5_95": round(float(np.abs(diff[..., c]).max()), 3),
            "max_median": round(float(np.abs(diff[..., levels == 0.5]).max()), 3)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=16)
    a = ap.parse_args()
    from chronos import Chronos3Pipeline
    pipe = Chronos3Pipeline.from_pretrained(a.model, device_map="cpu")
    L = lv(pipe)
    data = {s: make_scenario(s, a.n) for s in SCENARIOS}
    R: dict = {}

    # A. all-dry context: what is forecast, and which pipeline step produces it
    z = data["all_zero"]["context"][:1]
    R["A_all_zero"] = {
        "default_day1_levels": at(perstep(pipe, z, 7)[:, :, 0], L),
        "raw_day1_levels": at(perstep(pipe, z, 7, raw=True)[:, :, 0], L),
        "no_upsampling_day1_levels": at(perstep(pipe, z, 7, context_upsampling=False)[:, :, 0], L),
        "default_all_days_q999": [round(float(v), 2) for v in perstep(pipe, z, 7)[0, -1]],
        "agg_sum7_levels": at(aggregate(pipe, z, "sum", 7), L),
        "agg_max7_levels": at(aggregate(pipe, z, "max", 7), L),
        "implied_P_rain_gt0_day1": float(1 - L[perstep(pipe, z, 7)[0, :, 0] <= 0].max(initial=0)),
    }

    # B. does the day-1 forecast depend on the requested horizon? (by quantile band)
    R["B_day1_vs_horizon"] = {}
    for s in ("seasonal_window", "extreme_recent", "single_spike", "wet_season"):
        c = data[s]["context"]
        d1 = {h: perstep(pipe, c, h)[:, :, 0] for h in HORIZONS}
        r1 = {h: perstep(pipe, c, h, raw=True)[:, :, 0] for h in HORIZONS}
        R["B_day1_vs_horizon"][s] = {"default_h1_vs_h7": by_band(d1[1] - d1[7], L),
                                     "raw_h1_vs_h7": by_band(r1[1] - r1[7], L)}

    # C. nesting violations across windows 1/3/7 days: how large, at which levels
    R["C_nesting"] = {}
    for s in SCENARIOS:
        c = data[s]["context"]
        row = {}
        for tag, kw in (("default", {}), ("raw", {"clip_nonnegative": False, "snap_integers": False}),
                        ("no_snap", {"snap_integers": False})):
            for agg, sign in (("sum", 1), ("max", 1), ("min", -1)):
                v = {h: aggregate(pipe, c, agg, h, **kw) for h in HORIZONS}
                viol = np.maximum(0, -sign * np.stack([v[3] - v[1], v[7] - v[3]]))  # (2, N, L) mm of violation
                viol[viol <= ATOL] = 0
                cen = (L >= CENTRAL[0]) & (L <= CENTRAL[1])
                row[f"{tag}.{agg}"] = {"frac": round(float((viol > 0).mean()), 4),
                                       "frac_central": round(float((viol[..., cen] > 0).mean()), 4),
                                       "max_mm": round(float(viol.max()), 3),
                                       "max_mm_central": round(float(viol[..., cen].max()), 3)}
        R["C_nesting"][s] = row

    # D. h*min <= sum <= h*max violations: are they all caused by snap_integers?
    R["D_sum_bounds"] = {}
    for s in SCENARIOS:
        c = data[s]["context"]
        row = {}
        for tag, kw in (("default", {}), ("no_snap", {"snap_integers": False})):
            n_bad = 0
            for h in HORIZONS:
                sm, mn, mx = (aggregate(pipe, c, x, h, **kw) for x in ("sum", "min", "max"))
                n_bad += int((~((h * mn <= sm + ATOL) & (sm <= h * mx + ATOL))).sum())
            row[tag] = n_bad
        R["D_sum_bounds"][s] = row

    # E. cross-learning: change of one series' forecast with its batch companions, by band
    x = data["wet_season"]["context"][:1]
    others = np.concatenate([data[s]["context"] for s in SCENARIOS if s != "nan_gaps"])
    alone, batch = perstep(pipe, x, 7), perstep(pipe, np.concatenate([x, others]), 7)[:1]
    R["E_cross_learning_on"] = by_band((alone - batch).transpose(0, 2, 1), L)  # levels last

    # F. probability of zero rain: after clipping, the highest level forecast at 0 mm (day 1) vs context dry share
    R["F_implied_dry_prob_day1"] = {}
    for s in SCENARIOS:
        c = data[s]["context"]
        q = perstep(pipe, c, 1)[:, :, 0]
        p0 = np.array([L[row <= 0].max(initial=0.0) for row in q])
        ctx_dry = np.nanmean(np.where(np.isnan(c), np.nan, c == 0), axis=1)
        R["F_implied_dry_prob_day1"][s] = {"mean_implied_P0": round(float(p0.mean()), 3),
                                           "mean_context_dry_share": round(float(np.nanmean(ctx_dry)), 3)}

    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "investigation.json").write_text(json.dumps(R, indent=2))
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
