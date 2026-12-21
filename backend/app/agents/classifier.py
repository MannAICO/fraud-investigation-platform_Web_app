"""A small trained intent classifier: TF-IDF features plus logistic regression.

Trained at start-up from data/training/intents.jsonl (about 200 hand-written examples that
are kept separate from every eval set). Training takes well under a second, so no model file
needs to be stored, and the result is the same on every run.
"""

from __future__ import annotations

import json
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline


class IntentClassifier:
    def __init__(self, training_file: Path) -> None:
        rows = [json.loads(line) for line in training_file.read_text().splitlines() if line.strip()]
        self.texts = [r["text"] for r in rows]
        self.labels = [r["label"] for r in rows]
        self.model = Pipeline([
            ("features", FeatureUnion([
                ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)),
                ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2)),
            ])),
            ("clf", LogisticRegression(C=8.0, max_iter=3000, class_weight="balanced")),
        ])
        self.model.fit(self.texts, self.labels)
        self.classes = list(self.model.classes_)

    def predict_proba(self, text: str) -> dict[str, float]:
        probs = self.model.predict_proba([text])[0]
        return {c: float(p) for c, p in zip(self.classes, probs)}
