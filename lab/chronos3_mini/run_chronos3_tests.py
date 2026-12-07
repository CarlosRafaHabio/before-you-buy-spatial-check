"""Computational test battery for Chronos-3 Mini on SYNTHETIC daily precipitation.

What this measures: that the published checkpoint loads and runs, the shape/ordering/sign/coherence properties of its
quantile and aggregate (sum/max/min) forecasts, determinism, batch dependence, latency, throughput and memory.
What this does NOT measure: meteorological forecast skill. Synthetic data cannot establish skill.

Usage:
  python -I run_chronos3_tests.py --model /path/to/chronos-3-mini --out results/ [--n-per-scenario 16]
  (--model may also be the Hub id "amazon/chronos-3-mini" with --revision COMMIT)

Exit code: 0 if no FAIL check, 1 otherwise. Results: OUT/results.json and OUT/summary.txt.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sys
import time
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from synthetic_precip import SCENARIOS, describe, make_scenario  # noqa: E402

CONTEXT_DAYS = 28
HORIZONS = (1, 3, 7)
AGGS = ("sum", "max", "min")
ATOL = 1e-3  # mm; float32 arithmetic on values up to a few hundred mm
#: the per-step forecasts the aggregation head is built from: no post-hoc averaging, clipping or rounding
RAW = dict(context_upsampling=False, symmetric_averaging=False, trend_differencing=False,
           clip_nonnegative=False, snap_integers=False)
RAW_AGG = dict(clip_nonnegative=False, snap_integers=False)  # the other adjustments are already off for aggregates


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.data: dict = {}

    def check(self, cid: str, desc: str, status: str, **detail) -> None:
        assert status in ("PASS", "FAIL", "INFO", "SKIP")
        self.checks.append({"id": cid, "desc": desc, "status": status, **detail})
        brief = {k: v for k, v in detail.items() if not isinstance(v, (list, dict))}
        print(f"[{status:4}] {cid:28} {desc} {brief if brief else ''}", flush=True)

    def ok(self, cid: str, desc: str, cond: bool, **detail) -> None:
        self.check(cid, desc, "PASS" if cond else "FAIL", **detail)


def rss_mb() -> float:
    try:
        import psutil
        return psutil.Process().memory_info().rss / 2**20
    except ImportError:
        return float("nan")


def peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux: KiB


def as_inputs(ctx: np.ndarray) -> list[np.ndarray]:
    return [row.astype(np.float32) for row in ctx]


def perstep(pipe, ctx, h, raw=False, **kw) -> np.ndarray:
    """(N, Q, h) per-step quantile forecasts of the single target."""
    out = pipe.predict(as_inputs(ctx), prediction_length=h, context_length=CONTEXT_DAYS, **(RAW if raw else {}), **kw)
    return np.stack([o[0].numpy() for o in out])


def aggregate(pipe, ctx, agg, h, pl=7, raw=False, **kw) -> np.ndarray:
    """(N, Q) quantiles of the ``agg`` of the first ``h`` forecast days (forecast horizon ``pl``)."""
    out = pipe.predict(as_inputs(ctx), prediction_length=pl, context_length=CONTEXT_DAYS, aggregation=agg,
                       aggregation_indices=list(range(h)), **(RAW_AGG if raw else {}), **kw)
    return np.stack([o[0, :, 0].numpy() for o in out])


def frac(mask: np.ndarray) -> float:
    return float(np.mean(mask)) if mask.size else 0.0


# --------------------------------------------------------------------------------------------------------- tests
def t0_model_info(pipe, rep: Report, load_seconds: float) -> None:
    m = pipe.model
    cfg = m.config
    n_params = sum(p.numel() for p in m.parameters())
    info = {
        "class": type(pipe).__name__, "model_context_length": pipe.model_context_length,
        "output_patch_size": pipe.model_output_patch_size, "model_prediction_length": pipe.model_prediction_length,
        "max_output_patches": pipe.max_output_patches, "quantiles": list(map(float, pipe.quantiles)),
        "use_aggregation_head": bool(getattr(cfg, "use_aggregation_head", False)),
        "has_text_config": getattr(cfg, "text_config", None) is not None,
        "n_parameters": int(n_params), "dtype": str(next(m.parameters()).dtype), "device": str(m.device),
        "d_model": cfg.d_model, "num_layers": cfg.num_layers, "load_seconds": round(load_seconds, 3),
        "rss_mb_after_load": round(rss_mb(), 1),
    }
    rep.data["model"] = info
    rep.check("T0.info", "model metadata", "INFO", **{k: v for k, v in info.items() if k != "quantiles"},
              n_quantiles=len(info["quantiles"]))
    rep.ok("T0.ctx28", "context of 28 days fits model_context_length", CONTEXT_DAYS <= info["model_context_length"])
    rep.ok("T0.h7", "horizon 7 within one forward pass (no autoregressive unrolling)",
           max(HORIZONS) <= info["model_prediction_length"], model_prediction_length=info["model_prediction_length"])
    rep.ok("T0.agghead", "checkpoint has the aggregation head (sum/max/min)", info["use_aggregation_head"])
    rep.ok("T0.quantiles_sym", "quantile levels symmetric and contain 0.5",
           0.5 in info["quantiles"] and np.allclose(info["quantiles"], 1 - np.array(info["quantiles"])[::-1]))


def t1_perstep(pipe, rep: Report, data: dict) -> None:
    for name, d in data.items():
        ctx = d["context"]
        first = {}
        for h in HORIZONS:
            q = perstep(pipe, ctx, h)
            qr = perstep(pipe, ctx, h, raw=True)
            first[h] = q[:, :, 0]
            pre = f"T1.{name}.h{h}"
            rep.ok(f"{pre}.shape", "shape (N, Q, h)", q.shape == (len(ctx), len(pipe.quantiles), h), shape=q.shape)
            rep.ok(f"{pre}.finite", "all quantiles finite", bool(np.isfinite(q).all()))
            rep.ok(f"{pre}.monotone", "quantiles non-decreasing in level (default)",
                   bool((np.diff(q, axis=1) >= -1e-6).all()), min_diff=float(np.diff(q, axis=1).min()))
            rep.ok(f"{pre}.monotone_raw", "quantiles non-decreasing in level (raw)",
                   bool((np.diff(qr, axis=1) >= -1e-6).all()))
            rep.ok(f"{pre}.nonneg", "default output >= 0 (clip_nonnegative)", bool((q >= 0).all()), min=float(q.min()))
            rep.check(f"{pre}.nonneg_raw", "raw model output below 0 (before clipping)", "INFO",
                      frac_negative=round(frac(qr < -ATOL), 4), min_raw=round(float(qr.min()), 4))
        d1 = float(np.abs(first[1] - first[7]).max())
        d3 = float(np.abs(first[3] - first[7]).max())
        rep.check(f"T1.{name}.day1_vs_horizon", "day-1 quantiles depend on requested horizon?", "INFO",
                  maxabs_h1_vs_h7=round(d1, 4), maxabs_h3_vs_h7=round(d3, 4))


def t2_aggregation(pipe, rep: Report, data: dict) -> None:
    if not getattr(pipe.model.config, "use_aggregation_head", False):
        rep.check("T2", "aggregation tests", "SKIP", reason="checkpoint without aggregation head")
        return
    for name, d in data.items():
        ctx = d["context"]
        n = len(ctx)
        raw_ps = perstep(pipe, ctx, 7, raw=True)  # the per-step forecasts the head starts from
        res = {}
        for raw in (False, True):
            tag = "raw" if raw else "def"
            A = {(a, h): aggregate(pipe, ctx, a, h, raw=raw) for a in AGGS for h in HORIZONS}
            res[tag] = A
            for (a, h), v in A.items():
                pre = f"T2.{name}.{tag}.{a}.h{h}"
                rep.ok(f"{pre}.shape_finite", "shape (N, Q) and finite",
                       v.shape == (n, len(pipe.quantiles)) and bool(np.isfinite(v).all()))
                rep.ok(f"{pre}.monotone", "quantiles non-decreasing", bool((np.diff(v, axis=1) >= -1e-6).all()))
                if raw:
                    rep.check(f"{pre}.nonneg", "raw aggregate below 0", "INFO",
                              frac_negative=round(frac(v < -ATOL), 4), min=round(float(v.min()), 4))
                else:
                    rep.ok(f"{pre}.nonneg", "aggregate >= 0", bool((v >= 0).all()), min=float(v.min()))
            for h in HORIZONS:
                s, mx, mn = A[("sum", h)], A[("max", h)], A[("min", h)]
                pre = f"T2.{name}.{tag}.h{h}"
                rep.ok(f"{pre}.min_le_max", "min_q <= max_q", bool((mn <= mx + ATOL).all()))
                lo, hi = (h * mn <= s + ATOL), (s <= h * mx + ATOL)
                rep.ok(f"{pre}.sum_bounds", "h*min_q <= sum_q <= h*max_q (pathwise-implied bound)",
                       bool(lo.all() and hi.all()), frac_violations=round(1 - frac(lo & hi), 4))
            # nesting across horizons: pathwise sum/max grow and min shrinks with the window (nonnegative series)
            for a, sign in (("sum", 1), ("max", 1), ("min", -1)):
                v1, v3, v7 = (A[(a, h)] for h in HORIZONS)
                good = (sign * (v3 - v1) >= -ATOL) & (sign * (v7 - v3) >= -ATOL)
                rep.ok(f"T2.{name}.{tag}.{a}.nesting", f"{a} quantiles monotone across windows 1<=3<=7 days",
                       bool(good.all()), frac_violations=round(1 - frac(good), 4))
            if raw:
                for a in AGGS:  # a 1-day aggregate is the 1-day forecast
                    diff = float(np.abs(A[(a, 1)] - raw_ps[:, :, 0]).max())
                    rep.ok(f"T2.{name}.raw.{a}.h1_eq_perstep", "1-day aggregate == raw per-step day-1 forecast",
                           diff <= ATOL, maxabs=round(diff, 6))
                for h in HORIZONS:  # Frechet-type bounds against the head's own per-step quantiles
                    ok_max = A[("max", h)] >= raw_ps[:, :, :h].max(-1) - ATOL
                    ok_min = A[("min", h)] <= raw_ps[:, :, :h].min(-1) + ATOL
                    rep.ok(f"T2.{name}.raw.h{h}.frechet", "max_q >= max_t q_t and min_q <= min_t q_t (raw per-step)",
                           bool(ok_max.all() and ok_min.all()), frac_violations=round(1 - frac(ok_max & ok_min), 4))
        # coherence with the DEFAULT per-step API (upsampled; what a user gets from predict() without aggregation)
        A = res["def"]
        for h in HORIZONS:
            ps = perstep(pipe, ctx, h)
            ok = (A[("max", h)] >= ps.max(-1) - ATOL) & (A[("min", h)] <= ps.min(-1) + ATOL)
            ratio = np.median(A[("sum", h)][:, list(pipe.quantiles).index(0.5)]) / max(
                float(np.median(ps[:, list(pipe.quantiles).index(0.5)].sum(-1))), 1e-9)
            rep.check(f"T2.{name}.def.h{h}.vs_default_perstep",
                      "aggregates vs default per-step forecasts (not guaranteed coherent)", "INFO",
                      frac_bound_violations=round(1 - frac(ok), 4),
                      median_ratio_aggsum_to_sum_of_medians=round(float(ratio), 4))
            if h < 7:
                diffs = {a: float(np.abs(aggregate(pipe, ctx, a, h, pl=h) - A[(a, h)]).max()) for a in AGGS}
                rep.check(f"T2.{name}.def.h{h}.pl_dependence",
                          "aggregate with prediction_length=h vs 7 (same steps)", "INFO",
                          **{f"maxabs_{a}": round(v, 4) for a, v in diffs.items()})


def t3_determinism(pipe, rep: Report, data: dict) -> None:
    ctx = data["seasonal_window"]["context"]
    a, b = perstep(pipe, ctx, 7), perstep(pipe, ctx, 7)
    rep.ok("T3.determinism", "identical outputs on repeated call (CPU)", bool(np.array_equal(a, b)),
           maxabs=float(np.abs(a - b).max()))


def t4_batch_dependence(pipe, rep: Report, data: dict) -> None:
    x = data["wet_season"]["context"][:1]
    others = np.concatenate([d["context"] for k, d in data.items() if k != "nan_gaps"])
    med = list(pipe.quantiles).index(0.5)
    alone = perstep(pipe, x, 7)
    batch = perstep(pipe, np.concatenate([x, others]), 7)[:1]
    alone_i = perstep(pipe, x, 7, cross_learning=False)
    batch_i = perstep(pipe, np.concatenate([x, others]), 7, cross_learning=False)[:1]
    d_cl = float(np.abs(alone - batch).max())
    d_ind = float(np.abs(alone_i - batch_i).max())
    rep.check("T4.cross_learning_on", "forecast of one series changes with batch companions (default)", "INFO",
              maxabs_mm=round(d_cl, 4), maxabs_median_mm=round(float(np.abs(alone - batch)[:, med].max()), 4))
    rep.ok("T4.cross_learning_off", "cross_learning=False: forecast independent of batch", d_ind <= ATOL,
           maxabs_mm=round(d_ind, 6))


def t5_edges(pipe, rep: Report, data: dict) -> None:
    z = perstep(pipe, data["all_zero"]["context"][:2], 7)
    rep.check("T5.all_zero", "28 dry days -> forecast", "INFO", max_any_quantile=float(z.max()))
    nan_ctx = np.full((1, CONTEXT_DAYS), np.nan)
    rep.ok("T5.all_nan", "all-missing context -> zero fallback", bool((perstep(pipe, nan_ctx, 7) == 0).all()))
    rng = np.random.default_rng(7)
    long = make_scenario("seasonal_window", 4, context_days=90, seed=11)["context"]
    q_long = np.stack([o[0].numpy() for o in pipe.predict(as_inputs(long), prediction_length=7,
                                                          context_length=CONTEXT_DAYS)])
    q_short = perstep(pipe, long[:, -CONTEXT_DAYS:], 7)
    rep.ok("T5.truncation", "90-day input with context_length=28 == last-28-day input",
           float(np.abs(q_long - q_short).max()) <= ATOL, maxabs=float(np.abs(q_long - q_short).max()))
    short = perstep(pipe, data["wet_season"]["context"][:, -10:], 7)
    rep.ok("T5.short_context", "10-day context runs and is finite", bool(np.isfinite(short).all()))
    ints = perstep(pipe, data["integer_mm"]["context"], 7)
    rep.check("T5.integer_snap", "integer-valued context -> rounded quantiles (snap_integers)", "INFO",
              all_integer=bool(np.all(ints == np.round(ints))))
    _ = rng


def t6_performance(pipe, rep: Report, n_repeat: int = 10) -> None:
    perf = {"torch_threads": torch.get_num_threads()}
    one = make_scenario("seasonal_window", 1)["context"]

    def timeit(fn, reps=n_repeat, warm=2):
        for _ in range(warm):
            fn()
        ts = []
        for _ in range(reps):
            t0 = time.perf_counter()
            fn()
            ts.append(time.perf_counter() - t0)
        return float(np.median(ts)), float(np.percentile(ts, 90))

    for h in HORIZONS:
        for raw in (False, True):
            med, p90 = timeit(lambda: perstep(pipe, one, h, raw=raw))
            perf[f"latency_1series_h{h}_{'raw' if raw else 'default'}_ms"] = {"median": med * 1e3, "p90": p90 * 1e3}
            rep.check(f"T6.latency.h{h}.{'raw' if raw else 'default'}", "1 series, per-step", "INFO",
                      median_ms=round(med * 1e3, 2), p90_ms=round(p90 * 1e3, 2))
    if getattr(pipe.model.config, "use_aggregation_head", False):
        med, p90 = timeit(lambda: aggregate(pipe, one, "sum", 7))
        perf["latency_1series_agg_sum_h7_ms"] = {"median": med * 1e3, "p90": p90 * 1e3}
        rep.check("T6.latency.agg_sum_h7", "1 series, aggregate sum over 7 days", "INFO",
                  median_ms=round(med * 1e3, 2), p90_ms=round(p90 * 1e3, 2))
    thr = []
    for n in (1, 8, 32, 128, 512, 2048):
        ctx = make_scenario("seasonal_window", n, seed=99)["context"]
        for bs, cl in ((128, False), (512, False), (128, True)):
            if n > 512 and cl:
                continue
            reps = 3 if n >= 512 else 5
            med, _ = timeit(lambda: perstep(pipe, ctx, 7, batch_size=bs, cross_learning=cl), reps=reps, warm=1)
            row = {"n_series": n, "batch_size": bs, "cross_learning": cl, "seconds": med,
                   "series_per_s": n / med, "rss_mb": rss_mb(), "peak_rss_mb": peak_rss_mb()}
            thr.append(row)
            rep.check(f"T6.throughput.n{n}.bs{bs}.cl{int(cl)}", "batch per-step h=7 (default)", "INFO",
                      seconds=round(med, 4), series_per_s=round(n / med, 1), peak_rss_mb=round(peak_rss_mb(), 1))
    perf["throughput"] = thr
    perf["peak_rss_mb"] = peak_rss_mb()
    rep.data["performance"] = perf


# ---------------------------------------------------------------------------------------------------------- main
def run_battery(pipe, out: Path, label: str, n_per_scenario: int, load_seconds: float, perf: bool = True) -> int:
    out.mkdir(parents=True, exist_ok=True)
    rep = Report()
    rep.data["label"] = label
    rep.data["environment"] = {
        "python": sys.version.split()[0], "platform": platform.platform(), "cpu_count": os.cpu_count(),
        "torch": torch.__version__, "numpy": np.__version__, "cuda_available": torch.cuda.is_available(),
    }
    try:
        import chronos, transformers
        rep.data["environment"].update(chronos=chronos.__about__.__version__, transformers=transformers.__version__)
    except Exception:  # noqa: BLE001
        pass
    data = {s: make_scenario(s, n_per_scenario) for s in SCENARIOS}
    rep.data["scenarios"] = {s: {**d["meta"], **describe(d["context"])} for s, d in data.items()}
    t_start = time.perf_counter()
    t0_model_info(pipe, rep, load_seconds)
    for fn in (t1_perstep, t2_aggregation, t3_determinism, t4_batch_dependence, t5_edges):
        try:
            fn(pipe, rep, data)
        except Exception as e:  # noqa: BLE001  a crash is a finding, not a reason to lose the other results
            rep.check(f"{fn.__name__}.crash", "test raised", "FAIL", error=f"{type(e).__name__}: {e}")
    if perf:
        t6_performance(pipe, rep)
    rep.data["battery_seconds"] = time.perf_counter() - t_start
    rep.data["checks"] = rep.checks
    counts = {s: sum(c["status"] == s for c in rep.checks) for s in ("PASS", "FAIL", "INFO", "SKIP")}
    rep.data["counts"] = counts
    (out / "results.json").write_text(json.dumps(rep.data, indent=2, default=str))
    fails = [c for c in rep.checks if c["status"] == "FAIL"]
    lines = [f"LABEL: {label}", f"counts: {counts}", "FAILS:"] + [f"  {c['id']}: {c['desc']} "
             f"{ {k: v for k, v in c.items() if k not in ('id', 'desc', 'status')} }" for c in fails]
    (out / "summary.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 1 if fails else 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="local checkpoint dir, or Hub id amazon/chronos-3-mini")
    ap.add_argument("--revision", default=None, help="Hub commit (only with a Hub id)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n-per-scenario", type=int, default=16)
    ap.add_argument("--threads", type=int, default=None)
    ap.add_argument("--no-perf", action="store_true")
    a = ap.parse_args()
    if a.threads:
        torch.set_num_threads(a.threads)
    from chronos import Chronos3Pipeline
    kw = {"device_map": "cpu"}
    if a.revision:
        kw["revision"] = a.revision
    t0 = time.perf_counter()
    pipe = Chronos3Pipeline.from_pretrained(a.model, **kw)
    load_s = time.perf_counter() - t0
    sys.exit(run_battery(pipe, a.out, f"CHRONOS-3 MINI ({a.model} @ {a.revision or 'local'})",
                         a.n_per_scenario, load_s, perf=not a.no_perf))


if __name__ == "__main__":
    main()
