"""HARNESS DRY-RUN — NOT CHRONOS-3 MINI. NOT A FORECASTING RESULT.

Builds a tiny Chronos3Model from the installed chronos-forecasting 3.0.0 code with RANDOM weights and runs the same
battery as run_chronos3_tests.py. Purpose, and only purpose:
  1. prove the test scripts run end to end, so the real checkpoint can be tested as soon as it is reachable;
  2. separate properties ENFORCED BY THE CODE (they hold for any weights: quantile ordering, min<=mean<=max,
     Frechet-type bounds of the aggregation head, clipping, determinism, truncation) from properties that depend on
     the trained weights (raw non-negativity, nesting across windows, coherence with the default per-step API,
     batch dependence magnitudes) — the latter are meaningless here.
Timings are of a toy network and say nothing about Chronos-3 Mini.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_chronos3_tests import run_battery  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n-per-scenario", type=int, default=8)
    a = ap.parse_args()
    torch.manual_seed(0)
    from chronos import Chronos3Pipeline
    from chronos.chronos3 import Chronos3Config, Chronos3Model

    quantiles = [0.01, 0.05] + [round(0.1 * i, 1) for i in range(1, 10)] + [0.95, 0.99]
    cfg = Chronos3Config(
        d_model=128, d_kv=32, d_ff=256, num_layers=2, num_heads=4, use_aggregation_head=True,
        chronos_config=dict(context_length=512, input_patch_size=16, input_patch_stride=16, output_patch_size=16,
                            quantiles=quantiles, max_output_patches=4),
    )
    model = Chronos3Model(cfg).eval()
    pipe = Chronos3Pipeline(model)
    code = run_battery(pipe, a.out, "HARNESS DRY-RUN: RANDOM-INIT TOY MODEL — NOT CHRONOS-3 MINI",
                       a.n_per_scenario, load_seconds=0.0, perf=True)
    sys.exit(code)


if __name__ == "__main__":
    main()
