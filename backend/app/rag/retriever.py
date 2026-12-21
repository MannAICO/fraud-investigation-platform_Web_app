"""Hybrid policy retrieval inside PostgreSQL.

Two searches run on the same table:
- Full-text search (tsvector, ranked with ts_rank_cd): good at exact policy words.
- Vector search (pgvector cosine distance): good at meaning when the wording differs.
Their rankings are merged with Reciprocal Rank Fusion (RRF), a standard, tuning-free way to
combine ranked lists. Exposed as a LangChain retriever so the agent can use it like any other.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db.models import PolicyChunk
from .embeddings import embedder_for

RRF_K = 60
STOP = set("a an and are as at be by for from has have i if in is it its me my of on or that the this to was "
           "were will with you your we our they them not no but so".split())


def _or_query(q: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", q.lower()) if w not in STOP and len(w) > 1]
    return " | ".join(dict.fromkeys(words))


def hybrid_search(db: Session, query: str, k: int = 5) -> list[dict[str, Any]]:
    candidates = 20
    fts: list[str] = []
    tsq = _or_query(query)
    if tsq:
        rows = db.execute(text("""
            SELECT section_id FROM policy_chunks
            WHERE tsv @@ to_tsquery('english', :q)
            ORDER BY ts_rank_cd(tsv, to_tsquery('english', :q)) DESC
            LIMIT :n"""), {"q": tsq, "n": candidates}).fetchall()
        fts = [r[0] for r in rows]

    model_name = db.execute(select(PolicyChunk.embedding_model).limit(1)).scalar()
    vec: list[str] = []
    if model_name:
        qv = embedder_for(model_name).embed([query])[0]
        rows = db.execute(select(PolicyChunk.section_id).order_by(PolicyChunk.embedding.cosine_distance(qv))
                          .limit(candidates)).fetchall()
        vec = [r[0] for r in rows]

    scores: dict[str, float] = {}
    for ranked in (fts, vec):
        for rank, sid in enumerate(ranked):
            scores[sid] = scores.get(sid, 0.0) + 1.0 / (RRF_K + rank + 1)
    top = sorted(scores, key=scores.get, reverse=True)[:k]
    chunks = {c.section_id: c for c in db.execute(select(PolicyChunk).where(PolicyChunk.section_id.in_(top))).scalars()}
    return [{"section_id": sid, "title": chunks[sid].title, "text": chunks[sid].text, "doc": chunks[sid].doc,
             "score": round(scores[sid], 5),
             "fts_rank": fts.index(sid) + 1 if sid in fts else None,
             "vector_rank": vec.index(sid) + 1 if sid in vec else None} for sid in top]


class PolicyRetriever(BaseRetriever):
    """LangChain retriever over the bank policy sections."""

    db: Any
    k: int = 5

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        return [Document(page_content=h["text"], metadata={k: v for k, v in h.items() if k != "text"})
                for h in hybrid_search(self.db, query, self.k)]
