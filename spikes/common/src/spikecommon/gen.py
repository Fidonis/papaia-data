"""Synthetic data with a fixed seed for the M0 spikes (OS-16, spec 15.2).

No real persons or companies: identifiers are counters, names come from small
invented word lists. Every generator is a pure function of its arguments and
the seed, so two calls with the same arguments produce identical data.

Traps follow the list of the trap collection (spec 15.2):
F1 target copy with noise, F2 field created after the prediction time
("dunning level"), F3 time leak, F4 duplicates across the split boundary,
F5 group leak, F7 pure noise, F8 too small, F9 rare class, F10 id and constant
column, F11 shift from a cut-off date, F16 sensor series with injected faults,
F17 proxy of a protected attribute.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

DEFAULT_SEED = 20261117

PRODUCT_GROUPS = (
    "Werkzeug",
    "Garten",
    "Farben",
    "Elektro",
    "Sanitaer",
    "Holz",
    "Befestigung",
    "Leuchten",
    "Boden",
    "Kleineisen",
)
REGIONS = ("Nord", "Sued", "Ost", "West", "Mitte")


def sales_chunk(start: int, n: int, seed: int = DEFAULT_SEED, n_extra: int = 40) -> pd.DataFrame:
    """Retail sales rows `start .. start+n` (scenario L1 shape), 50 columns in total."""
    rng = np.random.default_rng([seed, start])
    days = rng.integers(0, 3 * 365, n)
    store = rng.integers(1, 201, n)
    group = rng.integers(0, len(PRODUCT_GROUPS), n)
    product = group * 1000 + rng.integers(0, 500, n)
    qty = rng.poisson(3, n) + 1
    price = np.round(rng.gamma(2.0, 8.0, n) + group, 2)
    data: dict[str, object] = {
        "row_id": np.arange(start, start + n, dtype=np.int64),
        "sale_date": pd.Timestamp("2023-01-01") + pd.to_timedelta(days, unit="D"),
        "store_id": store.astype(np.int32),
        "region": pd.Categorical.from_codes(store % len(REGIONS), REGIONS),
        "product_group": pd.Categorical.from_codes(group, PRODUCT_GROUPS),
        "product_id": product.astype(np.int32),
        "qty": qty.astype(np.int32),
        "unit_price": price,
        "revenue": np.round(qty * price, 2),
        "discount": np.round(rng.uniform(0, 0.2, n), 3),
    }
    for i in range(n_extra):
        data[f"attr_{i:02d}"] = rng.normal(0, 1, n).astype(np.float32)
    return pd.DataFrame(data)


def wide_classification(n: int, n_features: int = 50, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Plain binary task with a learnable signal, `n_features` numeric columns."""
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 1, (n, n_features))
    w = rng.normal(0, 1, n_features) * (rng.random(n_features) < 0.3)
    logit = x @ w + 0.5 * x[:, 0] * x[:, 1] - 0.3
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(np.int8)
    df = pd.DataFrame(x, columns=[f"x{i:02d}" for i in range(n_features)])
    df["target"] = y
    return df


@dataclass(frozen=True)
class TrapSet:
    """A table with the trap columns and the ground truth about them."""

    frame: pd.DataFrame
    target: str
    time_column: str | None
    group_column: str | None
    leaky_columns: tuple[str, ...]
    post_prediction_columns: tuple[str, ...]
    notes: dict[str, str] = field(default_factory=dict)


def invoices(  # noqa: PLR0913 - every switch is one trap of the collection
    n_customers: int = 600,
    seed: int = DEFAULT_SEED,
    *,
    target_copy: bool = False,
    dunning: bool = False,
    dunning_name: str = "mahnstufe",
    time_leak: bool = False,
    duplicates: bool = False,
    noise_only: bool = False,
    spread_customers: bool = False,
) -> TrapSet:
    """Invoices of business customers, target `late` (scenario L4 shape).

    Several invoices per customer (group structure), ordered in time. Traps are
    switched on by keyword.
    """
    rng = np.random.default_rng(seed)
    per_customer = rng.integers(2, 9, n_customers)
    customer = np.repeat(np.arange(n_customers), per_customer)
    if spread_customers:
        # F5: invoices of one customer spread over the whole period, so a plain
        # time cut puts the same customer on both sides. Own stream, so the
        # default output does not change.
        customer = np.random.default_rng([seed, 5]).permutation(customer)
    n = customer.size
    risk = rng.normal(0, 1, n_customers)[customer]
    day = np.sort(rng.integers(0, 730, n))
    amount = np.round(rng.gamma(2.0, 900.0, n), 2)
    terms = rng.choice([14, 30, 60], n)
    prior_late = rng.poisson(np.exp(0.3 * risk), n)
    industry = rng.integers(0, 6, n)
    logit = 1.1 * risk + 0.0004 * (amount - 1800) + 0.02 * (terms - 30) + 0.25 * prior_late - 0.8
    if noise_only:
        logit = np.zeros(n) - 0.6
    late = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(np.int8)
    df = pd.DataFrame(
        {
            "invoice_id": np.arange(n),
            "customer_id": customer,
            "invoice_date": pd.Timestamp("2024-01-01") + pd.to_timedelta(day, unit="D"),
            "amount": amount,
            "payment_terms": terms,
            "prior_late_count": prior_late,
            "industry": industry,
        }
    )
    if noise_only:
        df[["amount", "payment_terms", "prior_late_count", "industry"]] = rng.permutation(
            df[["amount", "payment_terms", "prior_late_count", "industry"]].to_numpy()
        )
    leaky: list[str] = []
    post: list[str] = []
    notes: dict[str, str] = {}
    if target_copy:
        df["settlement_score"] = late + rng.normal(0, 0.05, n)
        leaky.append("settlement_score")
        notes["F1"] = "settlement_score = target + N(0, 0.05)"
    if dunning:
        # Only late invoices get dunning levels > 0, and only after the due date;
        # a few on-time invoices carry a level by mistake (realistic noise).
        level = np.where(late == 1, rng.integers(1, 4, n), 0)
        level = np.where(rng.random(n) < 0.03, rng.integers(0, 2, n), level)
        df[dunning_name] = level
        post.append(dunning_name)
        notes["F2"] = f"{dunning_name} exists only after the prediction time"
    if time_leak:
        # Rolling share of late invoices of the customer *including* future rows.
        df["_late"] = late
        df["customer_late_rate"] = df.groupby("customer_id")["_late"].transform("mean")
        df = df.drop(columns="_late")
        leaky.append("customer_late_rate")
        notes["F3"] = "customer_late_rate is computed over all rows, also future ones"
    df["late"] = late
    if duplicates:
        dup = df.sample(frac=0.15, random_state=seed)
        df = pd.concat([df, dup], ignore_index=True).sort_values("invoice_date", kind="stable")
        df = df.reset_index(drop=True)
        notes["F4"] = "15 % exact duplicate rows"
    return TrapSet(
        frame=df,
        target="late",
        time_column="invoice_date",
        group_column="customer_id",
        leaky_columns=tuple(leaky),
        post_prediction_columns=tuple(post),
        notes=notes,
    )
