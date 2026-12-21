"""Load the policy documents into PostgreSQL: one chunk per policy section, with an embedding
for vector search and a generated tsvector column for full-text search.

Usage (from backend/):  python -m app.rag.ingest
"""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import delete

from ..config import settings
from ..db.models import PolicyChunk
from ..db.session import session_scope
from .embeddings import LocalEmbedder, OpenAIEmbedder


def parse_sections(policy_dir: Path) -> list[dict]:
    out = []
    for path in sorted(policy_dir.glob("*.md")):
        sid, title, lines = None, None, []
        for line in path.read_text().splitlines():
            m = re.match(r"^##\s+([A-Z]+-\d+)\s+(.*)$", line)
            if m:
                if sid:
                    out.append({"doc": path.name, "section_id": sid, "title": title, "text": "\n".join(lines).strip()})
                sid, title, lines = m.group(1), m.group(2).strip(), []
            elif sid:
                lines.append(line)
        if sid:
            out.append({"doc": path.name, "section_id": sid, "title": title, "text": "\n".join(lines).strip()})
    return out


def main() -> int:
    sections = parse_sections(settings.data_dir / "policies")
    texts = [f"{s['title']}. {s['text']}" for s in sections]
    embedder = OpenAIEmbedder() if settings.openai_api_key else LocalEmbedder.fit(texts)
    vectors = embedder.embed(texts)
    with session_scope() as db:
        db.execute(delete(PolicyChunk))
        for s, v in zip(sections, vectors):
            db.add(PolicyChunk(doc=s["doc"], section_id=s["section_id"], title=s["title"], text=s["text"],
                               embedding=v, embedding_model=embedder.name))
    print(f"Ingested {len(sections)} policy sections with {embedder.name} ({len(vectors[0])} dims)")
    return len(sections)


if __name__ == "__main__":
    main()
