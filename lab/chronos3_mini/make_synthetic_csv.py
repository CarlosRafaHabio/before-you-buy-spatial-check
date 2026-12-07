"""Writes the SYNTHETIC station CSV used to exercise evaluate_local.py (2 synthetic stations x 4 years, daily).
Markov-gamma generator with an annual cycle (synthetic_precip._markov_gamma), seed 5. Not real data.
Usage: python -I make_synthetic_csv.py OUT.csv"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from synthetic_precip import _markov_gamma  # noqa: E402

rng = np.random.default_rng(5)
rows = []
for sid in ("SYN_A", "SYN_B"):
    x = _markov_gamma(rng, 4 * 365, 0, p01_mean=0.25, p11_mean=0.6, mean_mm=9.0, amp=0.8)
    for d, v in zip(pd.date_range("2020-01-01", periods=len(x)), x):
        rows.append((sid, d.date().isoformat(), v))
pd.DataFrame(rows, columns=["series_id", "date", "precip_mm"]).to_csv(sys.argv[1], index=False)
