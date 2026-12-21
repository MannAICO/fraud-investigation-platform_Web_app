"""Text embeddings for policy retrieval.

- OpenAI (text-embedding-3-small) when OPENAI_API_KEY is set.
- Otherwise a local model: TF-IDF (words + character n-grams) reduced to 128 dimensions with
  truncated SVD (latent semantic analysis). Free, fast, and good enough for a small policy set.

Queries must use the same embedder that built the index; the retriever checks this.
"""

from __future__ import annotations

import json
from functools import lru_cache

import joblib
import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion, make_pipeline
from sklearn.preprocessing import Normalizer

from ..config import settings

LOCAL_NAME = "local-lsa-128"
LOCAL_PATH = settings.model_dir / "policy_embedder.joblib"


class LocalEmbedder:
    name = LOCAL_NAME

    def __init__(self, pipe) -> None:
        self.pipe = pipe

    @classmethod
    def fit(cls, texts: list[str]) -> "LocalEmbedder":
        # extra vocabulary so customer wording ("charged twice", "not mine") lands near policy wording
        extra = [json.loads(line)["text"] for line in (settings.data_dir / "training" / "intents.jsonl").read_text().splitlines() if line.strip()]
        corpus = texts + extra
        n = min(128, len(corpus) - 1)
        pipe = make_pipeline(
            FeatureUnion([("w", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")),
                          ("c", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2))]),
            TruncatedSVD(n_components=n, random_state=0),
            Normalizer(),
        )
        pipe.fit(corpus)
        settings.model_dir.mkdir(parents=True, exist_ok=True)
        joblib.dump(pipe, LOCAL_PATH)
        return cls(pipe)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.pipe.transform(texts).astype(np.float32).tolist()


class OpenAIEmbedder:
    def __init__(self) -> None:
        from langchain_openai import OpenAIEmbeddings

        self.name = f"openai-{settings.embedding_model}"
        self.client = OpenAIEmbeddings(model=settings.embedding_model, api_key=settings.openai_api_key,
                                       base_url=settings.openai_base_url, check_embedding_ctx_length=False)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.client.embed_documents(texts)


@lru_cache(maxsize=4)
def embedder_for(name: str):
    if name == LOCAL_NAME:
        return LocalEmbedder(joblib.load(LOCAL_PATH))
    return OpenAIEmbedder()
