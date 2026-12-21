"""Generate the synthetic data and load it into PostgreSQL (users are created by bootstrap.py).

Usage (from backend/):  python -m scripts.load_data
Safe to re-run: it empties the data tables first.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from data.generator.generate import generate  # noqa: E402



def copy_df(cur, table: str, df) -> None:
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    cols = ",".join(df.columns)
    with cur.copy(f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
        cp.write(buf.read())


def main() -> None:
    d = generate(pan_key=settings.pan_hash_key)
    with psycopg.connect(settings.psycopg_url) as conn, conn.cursor() as cur:
        # case data first, then customer logins (they reference customers), then the banking data
        cur.execute("TRUNCATE approvals, reports, missing_info, evidence, attachments, investigations, disputes, "
                    "notifications RESTART IDENTITY CASCADE")
        cur.execute("DELETE FROM password_tokens WHERE user_id IN (SELECT id FROM users WHERE customer_id IS NOT NULL)")
        cur.execute("DELETE FROM users WHERE customer_id IS NOT NULL")
        cur.execute("TRUNCATE transactions, cards, merchants RESTART IDENTITY CASCADE")
        cur.execute("DELETE FROM customers")
        copy_df(cur, "customers", d.customers)
        copy_df(cur, "cards", d.cards)
        copy_df(cur, "merchants", d.merchants)
        copy_df(cur, "transactions", d.transactions)
        conn.commit()
    t = d.transactions
    print(f"Loaded {len(d.customers)} customers, {len(d.merchants)} merchants, {len(t)} transactions "
          f"({int(t.is_fraud.sum())} fraud)")


if __name__ == "__main__":
    main()
