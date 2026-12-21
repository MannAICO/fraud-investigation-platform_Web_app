"""Train and evaluate the fraud model.

Method (written so a reviewer can trust the numbers):
1. Split by TIME, not at random: train on the first 60% of the period, choose the model and
   threshold on the next 20% (validation), and report on the last 20% (test), which the model
   never saw. This mimics deploying on future transactions.
2. Compare three approaches on the same test data: a simple rules score (what many teams start
   with), logistic regression, and gradient boosting.
3. Fraud is rare (~1%), so accuracy is meaningless. We report precision, recall, F1, ROC-AUC and
   PR-AUC, plus recall per fraud pattern.

Usage (from backend/):  python -m app.ml.train
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import update

from ..config import ROOT, settings
from ..db.models import MLModel
from ..db.session import engine, session_scope
from .features import FEATURE_LABELS, FEATURES, compute_features, load_frame

SEED = 42


def rules_score(X: pd.DataFrame) -> np.ndarray:
    """A typical hand-written rules score, used as the baseline the ML model has to beat."""
    s = (30 * X.new_merchant + 25 * X.is_foreign + 20 * X.is_online + 15 * (X.amount_ratio > 3)
         + 10 * X.is_night)
    return (s / 100).to_numpy()


def metrics(y: np.ndarray, p: np.ndarray, thr: float) -> dict:
    pred = (p >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y, p)), 4),
        "pr_auc": round(float(average_precision_score(y, p)), 4),
        "threshold": round(float(thr), 4),
        "confusion": {"tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn)},
    }


def best_f1_threshold(y: np.ndarray, p: np.ndarray) -> float:
    prec, rec, thr = precision_recall_curve(y, p)
    f1 = 2 * prec * rec / np.clip(prec + rec, 1e-9, None)
    return float(thr[int(np.argmax(f1[:-1]))])


def main() -> dict:
    raw = load_frame(engine)
    feats = compute_features(raw)
    df = raw[["id", "ts", "is_fraud", "fraud_pattern"]].merge(feats, on="id").sort_values("ts").reset_index(drop=True)
    t0, t1 = df.ts.quantile(0.6), df.ts.quantile(0.8)
    train, valid, test = df[df.ts < t0], df[(df.ts >= t0) & (df.ts < t1)], df[df.ts >= t1]
    Xtr, ytr = train[FEATURES], train.is_fraud.astype(int).to_numpy()
    Xva, yva = valid[FEATURES], valid.is_fraud.astype(int).to_numpy()
    Xte, yte = test[FEATURES], test.is_fraud.astype(int).to_numpy()

    candidates = {
        "logistic_regression": make_pipeline(StandardScaler(),
                                             LogisticRegression(max_iter=3000, class_weight="balanced", C=0.5)),
        "gradient_boosting": HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31,
                                                            l2_regularization=1.0, class_weight="balanced",
                                                            random_state=SEED),
    }
    results, fitted = {}, {}
    for name, model in candidates.items():
        model.fit(Xtr, ytr)
        pva = model.predict_proba(Xva)[:, 1]
        thr = best_f1_threshold(yva, pva)          # threshold chosen on validation, never on test
        fitted[name] = (model, thr)
        results[name] = {"validation": metrics(yva, pva, thr),
                         "test": metrics(yte, model.predict_proba(Xte)[:, 1], thr)}
    rva = rules_score(Xva)
    rthr = best_f1_threshold(yva, rva)
    results["rules_baseline"] = {"validation": metrics(yva, rva, rthr), "test": metrics(yte, rules_score(Xte), rthr)}

    best = max(candidates, key=lambda n: results[n]["validation"]["pr_auc"])   # chosen on validation
    model, thr = fitted[best]
    pte = model.predict_proba(Xte)[:, 1]
    per_pattern = {}
    for pat, grp in test[test.is_fraud].groupby("fraud_pattern"):
        caught = (model.predict_proba(grp[FEATURES])[:, 1] >= thr).sum()
        per_pattern[pat] = {"cases": int(len(grp)), "recall": round(float(caught / len(grp)), 4)}
    imp = permutation_importance(model, Xva, yva, scoring="average_precision", n_repeats=5, random_state=SEED)
    importance = sorted(({"feature": f, "label": FEATURE_LABELS[f], "importance": round(float(m), 4)}
                         for f, m in zip(FEATURES, imp.importances_mean)), key=lambda x: -x["importance"])

    version = f"fraud-{best[:2]}-{datetime.now().strftime('%Y%m%d%H%M')}"
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    path = settings.model_dir / f"{version}.joblib"
    joblib.dump({"model": model, "features": FEATURES, "threshold": thr, "version": version,
                 "medians": Xtr.median().to_dict()}, path)

    summary = {
        "version": version, "algorithm": best, "threshold": round(thr, 4),
        "split": {"train": [str(train.ts.min()), str(train.ts.max()), int(len(train)), int(ytr.sum())],
                  "validation": [str(valid.ts.min()), str(valid.ts.max()), int(len(valid)), int(yva.sum())],
                  "test": [str(test.ts.min()), str(test.ts.max()), int(len(test)), int(yte.sum())]},
        "results": results, "per_pattern_recall": per_pattern, "feature_importance": importance,
    }
    with session_scope() as s:
        s.execute(update(MLModel).values(is_active=False))
        s.add(MLModel(version=version, algorithm=best, metrics=summary, threshold=thr, features=FEATURES,
                      artifact_path=str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path), is_active=True))
    (settings.model_dir / "latest_metrics.json").write_text(json.dumps(summary, indent=2))
    write_report(summary)
    return summary


def write_report(s: dict) -> None:
    pct = lambda x: f"{100 * x:.1f}%"  # noqa: E731
    lines = ["# Fraud model results", "",
             f"Chosen model: **{s['algorithm']}** (`{s['version']}`), chosen on validation PR-AUC. "
             f"Threshold {s['threshold']} (best F1 on validation).", "",
             "Time-based split: train on the first 60% of the period, validate on the next 20%, test on the last 20%.", "",
             "| Split | From | To | Transactions | Fraud |", "|---|---|---|---|---|"]
    for k, (a, b, n, f) in s["split"].items():
        lines.append(f"| {k} | {a[:10]} | {b[:10]} | {n:,} | {f} |")
    lines += ["", "## Test set (never seen during training or tuning)", "",
              "| Model | Precision | Recall | F1 | ROC-AUC | PR-AUC |", "|---|---|---|---|---|---|"]
    for name in ("rules_baseline", "logistic_regression", "gradient_boosting"):
        m = s["results"][name]["test"]
        mark = " (chosen)" if name == s["algorithm"] else ""
        lines.append(f"| {name}{mark} | {pct(m['precision'])} | {pct(m['recall'])} | {pct(m['f1'])} | {m['roc_auc']:.3f} | {m['pr_auc']:.3f} |")
    c = s["results"][s["algorithm"]]["test"]["confusion"]
    lines += ["", f"Confusion matrix (chosen model, test): TP {c['tp']}, FP {c['fp']}, FN {c['fn']}, TN {c['tn']:,}", "",
              "## Recall by fraud pattern (test)", "", "| Pattern | Fraud transactions | Caught |", "|---|---|---|"]
    for p, v in sorted(s["per_pattern_recall"].items()):
        lines.append(f"| {p} | {v['cases']} | {pct(v['recall'])} |")
    lines += ["", "## Most important features (permutation importance on validation)", "",
              "| Feature | Importance (drop in PR-AUC) |", "|---|---|"]
    for f in s["feature_importance"][:10]:
        lines.append(f"| {f['label']} | {f['importance']:.4f} |")
    out = ROOT / "evals" / "results"
    out.mkdir(parents=True, exist_ok=True)
    (out / "ml_metrics.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    s = main()
    print(json.dumps({k: s["results"][k]["test"] for k in s["results"]}, indent=1))
    print("chosen:", s["algorithm"], s["version"])
    sys.exit(0)
