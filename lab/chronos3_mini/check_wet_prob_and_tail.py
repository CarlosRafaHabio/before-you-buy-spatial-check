"""Two follow-up checks on SYNTHETIC data (not meteorological skill):
1. Upper tail of the forecast after an all-dry 28-day context, per day and level.
2. Implied P(rain >= 0.05 mm, i.e. >= 0.1 mm after rounding) on day 1 vs the TRUE probability of the synthetic
   generator (Markov chain with fixed p01/p11 in the wet_season and dry_season scenarios: truth = p11 if the last
   context day is wet, else p01, times P(gamma amount >= 0.05 mm), estimated by Monte Carlo).
Usage: python -I check_wet_prob_and_tail.py --model DIR --out DIR"""
import argparse, json, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_chronos3_tests import perstep  # noqa: E402
from synthetic_precip import make_scenario  # noqa: E402

PARAMS = {"wet_season": (0.45, 0.7, 12.0), "dry_season": (0.06, 0.25, 4.0)}  # p01, p11, mean_mm (amp = 0)


def exceed(q, levels, thr):
    """P(X >= thr) from monotone quantiles: 1 - (highest level whose quantile is < thr), linear in between."""
    below = q < thr
    if not below.any():
        return 1 - 0.0
    j = int(np.where(below)[0].max())
    if j == len(levels) - 1:
        return 1 - levels[-1]
    lo, hi = q[j], q[j + 1]
    f = levels[j] + (levels[j + 1] - levels[j]) * ((thr - lo) / (hi - lo) if hi > lo else 0.0)
    return 1 - f


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--model", required=True); ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    from chronos import Chronos3Pipeline
    pipe = Chronos3Pipeline.from_pretrained(a.model, device_map="cpu")
    L = np.array(pipe.quantiles)
    R = {}
    z = np.zeros((1, 28))
    for tag, kw in (("default", {}), ("raw", {"raw": True}), ("no_upsampling", {"context_upsampling": False})):
        q = perstep(pipe, z, 7, **kw)[0]
        R[f"all_zero_tail_{tag}"] = {str(lv): [round(float(v), 2) for v in q[int(np.argmin(np.abs(L - lv)))]]
                                     for lv in (0.95, 0.98, 0.99, 0.995, 0.999)}
    rng = np.random.default_rng(0)
    for s, (p01, p11, mean) in PARAMS.items():
        p_amt = float((rng.gamma(0.75, mean / 0.75, 200000) >= 0.05).mean())
        c = make_scenario(s, 64)["context"]
        for tag, kw in (("default", {}), ("no_upsampling", {"context_upsampling": False})):
            q = perstep(pipe, c, 1, **kw)[:, :, 0]
            model_p = np.array([exceed(row, L, 0.05) for row in q])
            true_p = np.where(c[:, -1] > 0, p11, p01) * p_amt
            R[f"wetprob_{s}_{tag}"] = {
                "mean_model_P_ge_0.1mm": round(float(model_p.mean()), 3), "mean_true_P": round(float(true_p.mean()), 3),
                "mean_abs_err": round(float(np.abs(model_p - true_p).mean()), 3),
                "brier_model": round(float(((model_p - true_p) ** 2).mean()), 4),
                "last_day_wet_model": round(float(model_p[c[:, -1] > 0].mean()), 3) if (c[:, -1] > 0).any() else None,
                "last_day_dry_model": round(float(model_p[c[:, -1] == 0].mean()), 3) if (c[:, -1] == 0).any() else None,
                "truth_wet_dry": [round(p11 * p_amt, 3), round(p01 * p_amt, 3)],
            }
    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "wetprob_tail.json").write_text(json.dumps(R, indent=2))
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
