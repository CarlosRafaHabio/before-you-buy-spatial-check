"""Rolling-origin evaluation of Chronos-3 Mini on LOCAL daily precipitation — to run on the machine that holds the data.

The data never leaves that machine: this script reads a local CSV and writes local results. Nothing is uploaded.

Input CSV columns: series_id, date (YYYY-MM-DD), precip_mm   (one row per station-day; gaps allowed as missing rows or
empty values). Each origin uses the previous 28 days as context and scores the next 1, 3 and 7 days.

Forecasts scored:
  chronos_perstep   daily quantiles from predict() (h = 7; day 1 is the 1-day forecast)
  chronos_agg       quantiles of the 3- and 7-day SUM and MAX from the aggregation head (if the checkpoint has one)
  clim              climatology: empirical quantiles of the same calendar window (+/- 15 days) in years BEFORE the origin
  ctx_empirical     empirical quantiles of the 28-day context (a naive persistence-of-distribution baseline)
  For window sums/maxima, clim and ctx_empirical use the empirical distribution of past 3-/7-day sums/maxima.

Metrics: CRPS approximated by the mean of twice the pinball loss over the shared quantile levels, interval coverage
(10-90 %, 1-99 % if available), Brier score for exceedance of thresholds, and the skill vs climatology with a
moving-block bootstrap confidence interval over origins.

Usage:
  python -I evaluate_local.py --model /path/chronos-3-mini --csv local.csv --out eval_out/ [--stride 7]
  python -I evaluate_local.py --dry-run-random-init --csv synthetic.csv --out tmp/   (PLUMBING CHECK ONLY)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

CTX = 28
LEVELS = np.array([0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99])
THRESHOLDS_MM = (1.0, 10.0, 25.0, 50.0)


# ------------------------------------------------------------------------------------------------------ metrics
def pinball(q: np.ndarray, y: np.ndarray, levels: np.ndarray) -> np.ndarray:
    """q (..., L), y (...) -> mean over levels of 2 * pinball loss (CRPS approximation), shape (...)."""
    d = y[..., None] - q
    return (2 * np.maximum(levels * d, (levels - 1) * d)).mean(-1)


def exceed_prob(q: np.ndarray, levels: np.ndarray, thr: float) -> np.ndarray:
    """P(Y > thr) from quantiles by linear interpolation of the CDF; clamped to [1 - max level, 1 - min level]
    (the quantiles carry no information beyond their outermost levels)."""
    out = np.empty(q.shape[:-1])
    for idx in np.ndindex(out.shape):
        qq = np.maximum.accumulate(q[idx])
        if thr < qq[0]:
            out[idx] = 1 - levels[0]
        elif thr >= qq[-1]:
            out[idx] = 1 - levels[-1]
        else:
            # flat stretches (e.g. many quantiles at 0 mm) -> take the highest level at that value
            j = np.searchsorted(qq, thr, side="right")
            lo, hi = qq[j - 1], qq[j]
            f = levels[j - 1] + (levels[j] - levels[j - 1]) * ((thr - lo) / (hi - lo) if hi > lo else 1.0)
            out[idx] = 1 - f
    return out


def empirical_q(samples: np.ndarray, levels: np.ndarray) -> np.ndarray:
    s = samples[np.isfinite(samples)]
    return np.quantile(s, levels) if s.size >= 10 else np.full(len(levels), np.nan)


def block_bootstrap_skill(score: np.ndarray, ref: np.ndarray, block: int = 10, n_boot: int = 1000,
                          seed: int = 0) -> tuple[float, float, float]:
    """Skill 1 - mean(score)/mean(ref) with a moving-block bootstrap 95 % CI over origins (time-ordered)."""
    ok = np.isfinite(score) & np.isfinite(ref)
    score, ref = score[ok], ref[ok]
    n = len(score)
    if n < 2 * block:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    starts = np.arange(n - block + 1)
    skills = []
    for _ in range(n_boot):
        idx = np.concatenate([np.arange(s, s + block) for s in rng.choice(starts, size=n // block)])
        skills.append(1 - score[idx].mean() / ref[idx].mean())
    return float(1 - score.mean() / ref.mean()), float(np.percentile(skills, 2.5)), float(np.percentile(skills, 97.5))


# --------------------------------------------------------------------------------------------------- forecasts
def chronos_forecasts(pipe, contexts: list[np.ndarray]) -> dict:
    """Per-step quantiles (N, L, 7) and, if available, aggregate quantiles {(agg, h): (N, L)} at LEVELS."""
    kw = dict(context_length=CTX, cross_learning=False, snap_integers=False)  # see README: batch dependence, rounding
    inputs = [c.astype(np.float32) for c in contexts]
    q, _ = pipe.predict_quantiles(inputs, prediction_length=7, quantile_levels=LEVELS.tolist(), **kw)
    out = {"perstep": np.stack([x[0].numpy() for x in q]).transpose(0, 2, 1)}  # (N, L, 7)
    if getattr(pipe.model.config, "use_aggregation_head", False):
        for agg in ("sum", "max"):
            for h in (3, 7):
                qa, _ = pipe.predict_quantiles(inputs, prediction_length=7, quantile_levels=LEVELS.tolist(),
                                               aggregation=agg, aggregation_indices=list(range(h)), **kw)
                out[(agg, h)] = np.stack([x[0, 0].numpy() for x in qa])
    return out


def run(pipe, df: pd.DataFrame, out: Path, stride: int, label: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for sid, g in df.groupby("series_id"):
        s = g.set_index("date")["precip_mm"].asfreq("D")
        v, dates = s.to_numpy(dtype=float), s.index
        origins = list(range(CTX, len(v) - 7 + 1, stride))
        if not origins:
            continue
        contexts = [v[t - CTX:t] for t in origins]
        fc = chronos_forecasts(pipe, contexts)
        for k, t in enumerate(origins):
            fut = v[t:t + 7]
            past = v[:t]
            doy = dates[t].day_of_year
            past_doy = dates[:t].day_of_year
            same_season = (np.abs(((past_doy - doy) + 182) % 365 - 182) <= 15) & (dates[:t].year < dates[t].year)
            for h in (1, 3, 7):
                y_sum, y_max = np.sum(fut[:h]), np.max(fut[:h])
                if not np.all(np.isfinite(fut[:h])):
                    continue
                psum = pd.Series(past).rolling(h).sum().to_numpy()
                pmax = pd.Series(past).rolling(h).max().to_numpy()
                ctx_sum = pd.Series(contexts[k]).rolling(h).sum().to_numpy()
                ctx_max = pd.Series(contexts[k]).rolling(h).max().to_numpy()
                cand = {
                    ("sum", "clim"): empirical_q(psum[same_season], LEVELS),
                    ("max", "clim"): empirical_q(pmax[same_season], LEVELS),
                    ("sum", "ctx_empirical"): empirical_q(ctx_sum, LEVELS),
                    ("max", "ctx_empirical"): empirical_q(ctx_max, LEVELS),
                }
                if h == 1:
                    cand[("sum", "chronos")] = fc["perstep"][k, :, 0]
                    cand[("max", "chronos")] = fc["perstep"][k, :, 0]
                elif ("sum", h) in fc:
                    cand[("sum", "chronos")] = fc[("sum", h)][k]
                    cand[("max", "chronos")] = fc[("max", h)][k]
                for (agg, model), q in cand.items():
                    y = y_sum if agg == "sum" else y_max
                    if not np.all(np.isfinite(q)):
                        continue
                    r = {"series_id": sid, "origin": dates[t].date().isoformat(), "h": h, "agg": agg, "model": model,
                         "y": y, "crps": float(pinball(q, np.array(y), LEVELS)), "q50": float(q[LEVELS == 0.5][0]),
                         "in_10_90": bool(q[LEVELS == 0.1][0] <= y <= q[LEVELS == 0.9][0]),
                         "in_1_99": bool(q[0] <= y <= q[-1])}
                    for thr in THRESHOLDS_MM:
                        p = float(exceed_prob(q[None], LEVELS, thr)[0])
                        r[f"brier_gt{thr:g}"] = (p - float(y > thr)) ** 2
                    rows.append(r)
    res = pd.DataFrame(rows)
    res.to_csv(out / "scores_per_origin.csv", index=False)
    # paired comparison: keep only (series, origin, h, agg) cases scored by every model
    n_models = res["model"].nunique()
    full = res.groupby(["series_id", "origin", "h", "agg"])["model"].transform("nunique") == n_models
    print(f"paired cases: {int(full.sum() / n_models)} of {res.groupby(['series_id', 'origin', 'h', 'agg']).ngroups}")
    res = res[full]
    summary = res.groupby(["agg", "h", "model"]).agg(
        n=("crps", "size"), crps=("crps", "mean"), cover_10_90=("in_10_90", "mean"), cover_1_99=("in_1_99", "mean"),
        **{f"brier_gt{t:g}": (f"brier_gt{t:g}", "mean") for t in THRESHOLDS_MM}).reset_index()
    skills = []
    for (agg, h), g in res.groupby(["agg", "h"]):
        piv = g.pivot_table(index=["series_id", "origin"], columns="model", values="crps").sort_index()
        if {"chronos", "clim"} <= set(piv.columns):
            sk, lo, hi = block_bootstrap_skill(piv["chronos"].to_numpy(), piv["clim"].to_numpy())
            n_pairs = int((piv["chronos"].notna() & piv["clim"].notna()).sum())
            skills.append({"agg": agg, "h": h, "crpss_vs_clim": sk, "ci95_lo": lo, "ci95_hi": hi, "n_pairs": n_pairs})
    summary.to_csv(out / "summary.csv", index=False)
    (out / "skill.json").write_text(json.dumps({"label": label, "skill_vs_climatology": skills}, indent=2))
    print(f"== {label}\n{summary.to_string(index=False)}\n{pd.DataFrame(skills).to_string(index=False)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--stride", type=int, default=7)
    ap.add_argument("--dry-run-random-init", action="store_true")
    a = ap.parse_args()
    df = pd.read_csv(a.csv, parse_dates=["date"])
    df["precip_mm"] = pd.to_numeric(df["precip_mm"], errors="coerce")
    if a.dry_run_random_init:
        import torch
        from chronos import Chronos3Pipeline
        from chronos.chronos3 import Chronos3Config, Chronos3Model
        torch.manual_seed(0)
        q = [0.01, 0.05] + [round(0.1 * i, 1) for i in range(1, 10)] + [0.95, 0.99]
        cfg = Chronos3Config(d_model=64, d_kv=16, d_ff=128, num_layers=1, num_heads=4, use_aggregation_head=True,
                             chronos_config=dict(context_length=512, input_patch_size=16, input_patch_stride=16,
                                                 output_patch_size=16, quantiles=q, max_output_patches=4))
        pipe, label = Chronos3Pipeline(Chronos3Model(cfg).eval()), "PLUMBING DRY-RUN: RANDOM WEIGHTS, NOT CHRONOS-3"
    else:
        if not a.model:
            ap.error("--model is required")
        from chronos import Chronos3Pipeline
        pipe, label = Chronos3Pipeline.from_pretrained(a.model, device_map="cpu"), f"chronos-3-mini @ {a.model}"
    run(pipe, df, a.out, a.stride, label)


if __name__ == "__main__":
    sys.exit(main())
