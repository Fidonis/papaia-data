"""S9 follow-up: check 2b (unit target rate) on 40 generated sets, 20 with F3.

Usage: uv run --project ../common python run_unit_rate.py
"""

import sys, json
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import numpy as np
import harness as h
from spikecommon.gen import invoices, wide_classification
cases = []
for s in range(10):
    cases.append((f"clean_{s}", invoices(seed=500 + s).frame, None))
    cases.append((f"spread_{s}", invoices(seed=600 + s, spread_customers=True).frame, None))
    cases.append((f"F3_{s}", invoices(seed=700 + s, time_leak=True).frame, "customer_late_rate"))
    cases.append((f"F3spread_{s}", invoices(seed=800 + s, time_leak=True, spread_customers=True).frame, "customer_late_rate"))
for name, df, leak in cases:
    sp = h.split(df, "late", "invoice_date", "customer_id")
    x = sp.train.drop(columns="late")
    r = h.unit_target_rate(x.drop(columns=["customer_id"]), sp.train["late"].to_numpy(), sp.train["customer_id"].to_numpy())
    print(json.dumps({"case": name, "leak": leak, "found": r, "train_rows": len(sp.train)}))
