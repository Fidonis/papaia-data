"""S10: ten lay reports from real runs on synthetic invoices, plus the answer key.

Each scenario is a run on generated data (fixed seed): time split, stage 0 is
a simple rule ("customer was late before"), the model is gradient boosting.
The verdict follows fixed rules with the four warning signs of spec 9.1 (10):
not better than the simple rule; too good to be true; strongly varying between
periods; the most important feature is not known at prediction time. Too little
data gives a refusal that names what is missing.

Writes reports/report-NN.md (German, the language of the test persons) and
key.json. Usage: uv run --project ../common python make_reports.py
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, precision_score, recall_score
from spikecommon.gen import invoices

HERE = Path(__file__).resolve().parent
FEATURES = ["amount", "payment_terms", "prior_late_count", "industry", "past_late_rate"]
MIN_TRAIN_POS, MIN_TEST_POS = 100, 30  # spec 9.1 (8)
TOO_GOOD_PR_AUC = 0.95
JUMP = 0.25  # more than 25 of 100 more found: hold and look
MIN_GAIN = 0.05  # five more of 100 late payments found
SWING = 0.15


@dataclass
class Scenario:
    name: str
    customers: int
    seed: int
    kwargs: dict[str, object]
    drift: bool = False
    post_known: tuple[str, ...] = ()
    debit: bool = False


SCENARIOS = [
    Scenario("sauber", 600, 1, {}, debit=True),
    Scenario("nur_rauschen", 600, 2, {"noise_only": True}),
    Scenario("zielkopie", 600, 3, {"target_copy": True}),
    Scenario("mahnstufe", 600, 4, {"dunning": True}, post_known=("mahnstufe",)),
    Scenario("zu_wenig", 40, 5, {}),
    Scenario("sauber_gross", 1500, 6, {}, debit=True),
    Scenario("zeitleck", 600, 7, {"time_leak": True}),
    Scenario("schwankend", 900, 8, {}, drift=True, debit=True),
    Scenario("sauber_2", 900, 9, {}, debit=True),
    Scenario("zu_wenig_2", 70, 10, {}),
]


def data(sc: Scenario) -> tuple[pd.DataFrame, list[str]]:
    ts = invoices(sc.customers, seed=sc.seed, **sc.kwargs)  # type: ignore[arg-type]
    df = ts.frame.copy()
    if sc.debit:
        # Payment by direct debit, known when the invoice is written: such
        # invoices are rarely late. A signal the simple rule does not see.
        rng = np.random.default_rng([sc.seed, 1])
        debit = rng.random(len(df)) < 0.4
        df["direct_debit"] = debit.astype(int)
        df.loc[debit, "late"] = (df.loc[debit, "late"].to_numpy() * (rng.random(int(debit.sum())) < 0.2)).astype(np.int8)
    if sc.drift:
        # From the second half of the second year, in alternating months, direct
        # debit stops protecting (e.g. a bank changes its collection run): the
        # model fits only every other month.
        month = df["invoice_date"].dt.month
        odd = (df["invoice_date"] >= "2025-07-01") & (month % 2 == 1) & (df["direct_debit"] == 1)
        rng = np.random.default_rng(sc.seed)
        df.loc[odd, "late"] = (rng.random(int(odd.sum())) < 0.6).astype(np.int8)
    # Share of late invoices of the customer so far, from earlier invoices only:
    # known at prediction time, unlike the F3 column that also counts later ones.
    df = df.sort_values("invoice_date", kind="stable")
    g = df.groupby("customer_id")["late"]
    df["past_late_rate"] = (g.cumsum() - df["late"]) / g.cumcount().replace(0, np.nan)
    extra = [c for c in df.columns if c not in {*FEATURES, "late", "invoice_id", "customer_id", "invoice_date"}]
    return df, FEATURES + extra


def _swing(yt: np.ndarray, p: np.ndarray, months: np.ndarray) -> float:
    vals = []
    for m in np.unique(months):
        sel = months == m
        if yt[sel].sum() >= 5 and (1 - yt[sel]).sum() >= 5:
            vals.append(average_precision_score(yt[sel], p[sel]))
    return float(max(vals) - min(vals)) if len(vals) >= 2 else 0.0


def run(sc: Scenario) -> dict[str, object]:
    df, feats = data(sc)
    df = df.sort_values("invoice_date", kind="stable")
    cut = df["invoice_date"].iloc[int(0.75 * len(df))]
    train = df[df["invoice_date"] < cut - pd.Timedelta(days=30)]
    test = df[df["invoice_date"] >= cut]
    out: dict[str, object] = {"scenario": sc.name, "rows": len(df), "train_pos": int(train["late"].sum()),
                              "test_pos": int(test["late"].sum()), "test_rows": len(test)}
    missing = []
    if out["train_pos"] < MIN_TRAIN_POS:  # type: ignore[operator]
        missing.append(f"mindestens {MIN_TRAIN_POS} verspätete Rechnungen zum Lernen (vorhanden: {out['train_pos']})")
    if out["test_pos"] < MIN_TEST_POS:  # type: ignore[operator]
        missing.append(f"mindestens {MIN_TEST_POS} verspätete Rechnungen zum Prüfen (vorhanden: {out['test_pos']})")
    if missing:
        out.update(verdict="absage", missing=missing, warnings=[])
        return out
    y, yt = train["late"].to_numpy(), test["late"].to_numpy()
    model = HistGradientBoostingClassifier(max_iter=200, random_state=0).fit(train[feats], y)
    p = model.predict_proba(test[feats])[:, 1]
    # Operating point: both warn as often as late invoices occurred in training,
    # so the sentence compares like with like. The rule ranks by earlier late
    # payments, ties by amount.
    k = round(float(y.mean()) * len(test))
    rule_score = test["prior_late_count"].to_numpy() + test["amount"].to_numpy() / 1e7
    rule = np.zeros(len(p), dtype=int)
    rule[np.argsort(-rule_score, kind="stable")[:k]] = 1
    flag = np.zeros(len(p), dtype=int)
    flag[np.argsort(-p, kind="stable")[:k]] = 1
    pr_model = average_precision_score(yt, p)
    pr_rule = average_precision_score(yt, rule_score)
    # Importance: loss of PR-AUC when a column is shuffled.
    rng = np.random.default_rng(0)
    imp = {}
    for c in feats:
        x = test[feats].copy()
        x[c] = rng.permutation(x[c].to_numpy())
        imp[c] = pr_model - average_precision_score(yt, model.predict_proba(x)[:, 1])
    top = max(imp, key=lambda c: imp[c])
    months = test["invoice_date"].dt.to_period("M").astype(str).to_numpy()
    swing = _swing(yt, p, months)
    # Small months swing by chance alone: compare with months shuffled at random.
    perm_rng = np.random.default_rng(1)
    chance = [_swing(yt, p, perm_rng.permutation(months)) for _ in range(200)]
    swing_chance = float(np.quantile(chance, 0.95))
    per_month = sorted(set(months))
    warnings = []
    m_rec, r_rec = recall_score(yt, flag), recall_score(yt, rule)
    # The verdict uses the figures the sentence shows: recall at equal warnings.
    if m_rec < r_rec + MIN_GAIN:
        warnings.append("nicht_besser")
    if pr_model > TOO_GOOD_PR_AUC or m_rec - r_rec > JUMP:
        warnings.append("zu_gut")
    if swing > SWING and swing > swing_chance:
        warnings.append("schwankend")
    if top in sc.post_known:
        warnings.append("merkmal_unbekannt")
    hard = {"nicht_besser", "zu_gut", "merkmal_unbekannt"}
    verdict = "rot" if hard & set(warnings) else "gelb" if warnings else "gruen"
    out.update(
        verdict=verdict, warnings=warnings, top_feature=top, swing=round(swing, 3), swing_chance_p95=round(swing_chance, 3),
        months=len(per_month),
        pr_auc_model=round(pr_model, 3), pr_auc_rule=round(pr_rule, 3),
        model_precision=round(100 * precision_score(yt, flag, zero_division=0)),
        model_recall=round(100 * recall_score(yt, flag)), rule_precision=round(100 * precision_score(yt, rule, zero_division=0)),
        rule_recall=round(100 * recall_score(yt, rule)), share_late=round(100 * yt.mean()),
    )
    return out


LIGHT = {"gruen": "🟢 GRÜN — einsetzbar", "gelb": "🟡 GELB — nur mit Vorsicht", "rot": "🔴 ROT — nicht einsetzen",
         "absage": "⚪ KEIN MODELL — zu wenig Daten"}
WARN = {
    "nicht_besser": "Das Modell ist nicht besser als die einfache Regel.",
    "zu_gut": "Das Ergebnis ist zu gut, um wahr zu sein. Vermutlich steckt die Antwort schon in den Daten.",
    "schwankend": "Die Trefferquote schwankt stark von Monat zu Monat.",
    "merkmal_unbekannt": "Das wichtigste Merkmal ({top}) ist zum Zeitpunkt der Vorhersage noch gar nicht bekannt.",
}
NAMES = {"amount": "Rechnungsbetrag", "payment_terms": "Zahlungsziel", "prior_late_count": "frühere Verspätungen",
         "industry": "Branche", "settlement_score": "Abrechnungskennwert", "mahnstufe": "Mahnstufe",
         "customer_late_rate": "Verspätungsquote des Kunden",
         "past_late_rate": "bisherige Verspätungsquote des Kunden", "direct_debit": "Lastschrift"}
ADVICE = {
    "gruen": "Empfehlung: Das Modell kann die einfache Regel ersetzen. Nach drei Monaten erneut prüfen.",
    "gelb": "Empfehlung: Nicht allein darauf verlassen; Ursache der Schwankung klären, bevor Entscheidungen daran hängen.",
    "rot": "Empfehlung: Nicht einsetzen. Weiter mit der einfachen Regel arbeiten.",
    "absage": "Empfehlung: Daten weiter sammeln und den Versuch später wiederholen.",
}


def render(i: int, r: dict[str, object]) -> str:
    v = str(r["verdict"])
    lines = [f"# Bericht {i:02d}: Vorhersage verspäteter Zahlungen", "", f"**Urteil: {LIGHT[v]}**", ""]
    if v == "absage":
        lines += ["Es wurde kein Modell gebaut. Es fehlt:", ""] + [f"- {m}" for m in r["missing"]]  # type: ignore[union-attr]
    else:
        lines += [
            f"Von 100 Warnungen des Modells trafen {r['model_precision']} zu, bei der einfachen Regel "
            f"(„wer schon öfter zu spät gezahlt hat, zuerst“) {r['rule_precision']}. Bei gleich vielen Warnungen "
            f"erkennt die Regel {r['rule_recall']} von 100 verspäteten Zahlungen, das Modell {r['model_recall']}.",
            "",
        ]
        if r["warnings"]:
            lines += ["Warnzeichen:", ""] + [
                "- " + WARN[w].format(top=NAMES.get(str(r["top_feature"]), r["top_feature"])) for w in r["warnings"]  # type: ignore[union-attr]
            ]
        else:
            lines += ["Keine Warnzeichen."]
        lines += ["", f"Geprüft an {r['test_rows']} Rechnungen der letzten Monate, die das Modell vorher nicht gesehen hat."]
    lines += ["", ADVICE[v], ""]
    return "\n".join(lines)


def main() -> None:
    (HERE / "reports").mkdir(exist_ok=True)
    results = [run(sc) for sc in SCENARIOS]
    for i, r in enumerate(results, 1):
        (HERE / "reports" / f"report-{i:02d}.md").write_text(render(i, r), encoding="utf-8")
    key = {f"report-{i:02d}": {"use": {"gruen": "ja", "gelb": "vorsicht", "rot": "nein", "absage": "nein"}[str(r["verdict"])],
                               "hits_per_100": r.get("model_precision")} for i, r in enumerate(results, 1)}
    (HERE / "key.json").write_text(json.dumps(key, indent=2) + "\n")
    print(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
