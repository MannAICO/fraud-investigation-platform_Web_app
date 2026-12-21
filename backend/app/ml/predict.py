"""Score one transaction with the active fraud model, and explain the score.

Explanation method: for each feature, swap in the typical (median) value from training and see
how much the fraud probability drops. Features that cause the biggest drop are the reasons.
Simple, model-agnostic and easy to explain to an analyst.
"""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from typing import Any, Optional

import joblib
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import ROOT
from ..db.models import MLModel, Transaction
from ..db.session import engine
from .features import FEATURE_LABELS, FEATURES, compute_features, load_frame


class FraudModel:
    def __init__(self, bundle: dict[str, Any]) -> None:
        self.model = bundle["model"]
        self.threshold = float(bundle["threshold"])
        self.version = bundle["version"]
        self.medians = bundle["medians"]

    def features_for(self, txn_id: str, card_id: str, ts) -> Optional[pd.Series]:
        frame = load_frame(engine, "WHERE t.card_id = :card AND t.ts BETWEEN :start AND :end",
                           {"card": card_id, "start": ts - timedelta(days=91), "end": ts})
        feats = compute_features(frame)
        row = feats[feats.id == txn_id]
        return row.iloc[0][FEATURES] if len(row) else None

    def score(self, txn: Transaction) -> dict[str, Any]:
        x = self.features_for(txn.id, txn.card_id, txn.ts)
        if x is None:
            return {"available": False}
        X = pd.DataFrame([x.values], columns=FEATURES)
        p = float(self.model.predict_proba(X)[0, 1])
        contributions = []
        for f in FEATURES:
            if X.at[0, f] == self.medians[f]:
                continue
            X2 = X.copy()
            X2.at[0, f] = self.medians[f]
            drop = p - float(self.model.predict_proba(X2)[0, 1])
            if drop > 0.01:
                contributions.append({"feature": f, "label": FEATURE_LABELS[f], "value": round(float(X.at[0, f]), 3),
                                      "impact": round(drop, 4)})
        contributions.sort(key=lambda c: -c["impact"])
        return {
            "available": True,
            "probability": round(p, 4),
            "threshold": round(self.threshold, 4),
            "flagged": p >= self.threshold,
            "model_version": self.version,
            "top_factors": contributions[:5],
            "features": {f: round(float(x[f]), 4) for f in FEATURES},
        }


@lru_cache(maxsize=1)
def _load(version: str, path: str) -> FraudModel:
    p = ROOT / path if not path.startswith("/") else path
    return FraudModel(joblib.load(p))


def active_model(db: Session) -> Optional[FraudModel]:
    row = db.execute(select(MLModel).where(MLModel.is_active.is_(True))).scalar_one_or_none()
    return _load(row.version, row.artifact_path) if row else None
