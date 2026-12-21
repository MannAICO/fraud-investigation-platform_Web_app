"""One-command setup for any database (local, Docker, CI, Render). Safe to run repeatedly:
each step is skipped if it has already been done.

  1. Apply database migrations (Alembic)
  2. Generate and load the synthetic data
     Users: in demo mode, demo staff + one demo customer login; otherwise the first admin from
     ADMIN_EMAIL / ADMIN_PASSWORD
  3. Train the fraud model (if there is no active model)
  4. Ingest the policy documents for RAG
  5. Create the LangGraph checkpoint tables
  6. Import the committed evaluation results so the Metrics page has numbers

Usage (from backend/):  python -m scripts.bootstrap [--reset]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import settings  # noqa: E402
from app.db.models import Dispute, EvalRun, MLModel, PolicyChunk, Transaction, User  # noqa: E402
from app.db.session import session_scope  # noqa: E402


def step(msg: str) -> None:
    print(f"==> {msg}", flush=True)


def main(reset: bool = False) -> None:
    step("Applying migrations")
    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "migrations"))
    command.upgrade(cfg, "head")

    with session_scope() as db:
        has_data = db.execute(select(func.count()).select_from(Transaction)).scalar() > 0
    if reset or not has_data:
        step("Loading synthetic data")
        from scripts import load_data
        load_data.main()
    else:
        step("Data already loaded")

    with session_scope() as db:
        model = db.execute(select(MLModel).where(MLModel.is_active.is_(True))).scalar_one_or_none()
        model_ok = model is not None and (ROOT / model.artifact_path).exists()
    if reset or not model_ok:
        step("Training fraud model")
        from app.ml import train
        s = train.main()
        t = s["results"][s["algorithm"]]["test"]
        print(f"    {s['algorithm']}: test precision {t['precision']:.3f}, recall {t['recall']:.3f}, F1 {t['f1']:.3f}, PR-AUC {t['pr_auc']:.3f}")
    else:
        step(f"Model {model.version} already active")

    with session_scope() as db:
        has_pol = db.execute(select(func.count()).select_from(PolicyChunk)).scalar() > 0
    pol_hash = policy_hash()
    hash_file = settings.model_dir / "policy_hash.txt"
    changed = not hash_file.exists() or hash_file.read_text().strip() != pol_hash
    if reset or not has_pol or changed or not (settings.model_dir / "policy_embedder.joblib").exists():
        step("Ingesting policies" + (" (policy files changed)" if has_pol and changed else ""))
        from app.rag import ingest
        ingest.main()
        hash_file.write_text(pol_hash)
    else:
        step("Policies already ingested")

    step("Setting up LangGraph checkpoints")
    from app.agents.graph import setup_checkpointer
    setup_checkpointer()

    with session_scope() as db:
        have = {r for r in db.execute(select(EvalRun.set_name)).scalars()}
        for f in sorted((ROOT / "evals" / "results").glob("*_results.json")):
            name = f.stem.replace("_results", "")
            if name not in have:
                m = json.loads(f.read_text())["metrics"]
                db.add(EvalRun(set_name=name, mode=m.get("mode", "offline"), metrics=m))
                step(f"Imported eval results: {name}")
    ensure_users()
    if settings.demo_mode:
        seed_demo_cases()
    step("Ready")


DEMO_STAFF = [
    ("USR-001", "Asha Analyst", "analyst@demo.bank", "analyst"),
    ("USR-002", "Omar Auditor", "auditor@demo.bank", "auditor"),
    ("USR-003", "Ada Admin", "admin@demo.bank", "admin"),
]
DEMO_CUSTOMER_EMAIL = "customer@demo.bank"
DEMO_PASSWORD = "demo1234"   # demo accounts on synthetic data only; shown on the sign-in page in demo mode


def policy_hash() -> str:
    import hashlib
    h = hashlib.sha256()
    for f in sorted((settings.data_dir / "policies").glob("*.md")):
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()


def demo_customer_id(db) -> str | None:
    """The demo customer is the one in the 'Forgotten purchase' example, so their portal has a case
    that is waiting for their answer."""
    from app.api.routers.core import examples
    ex = {e["label"]: e for e in examples(db=db, _=None)}
    return (ex.get("Forgotten purchase") or next(iter(ex.values()), {})).get("customer_id")


def ensure_users() -> None:
    from app.db.models import Customer
    from app.security.auth import hash_password
    with session_scope() as db:
        if settings.demo_mode:
            for uid, name, email, role in DEMO_STAFF:
                if not db.get(User, uid):
                    db.add(User(id=uid, name=name, email=email, role=role, password_hash=hash_password(DEMO_PASSWORD)))
            cid = demo_customer_id(db)
            if cid and not db.execute(select(User).where(User.email == DEMO_CUSTOMER_EMAIL)).scalar_one_or_none():
                cust = db.get(Customer, cid)
                db.add(User(id="USR-010", name=cust.full_name, email=DEMO_CUSTOMER_EMAIL, role="customer",
                            customer_id=cid, password_hash=hash_password(DEMO_PASSWORD)))
                step(f"Demo customer login linked to {cid}")
        elif settings.admin_email and settings.admin_password:
            has_admin = db.execute(select(User).where(User.role == "admin", User.active.is_(True))).first()
            if not has_admin:
                from app.services.accounts import check_password_rules
                check_password_rules(settings.admin_password)
                db.add(User(id="USR-ADMIN", name="Administrator", email=settings.admin_email.lower(), role="admin",
                            password_hash=hash_password(settings.admin_password)))
                step(f"Created admin {settings.admin_email}")
        if not db.execute(select(User).where(User.role == "admin")).first():
            print("    WARNING: no admin user. Set ADMIN_EMAIL and ADMIN_PASSWORD, or DEMO_MODE=true.")


def seed_demo_cases() -> None:
    """On a fresh demo database, open a few example cases (two already decided) so the UI isn't empty."""
    with session_scope() as db:
        if db.execute(select(func.count()).select_from(Dispute)).scalar():
            return
        from app.api.routers.core import examples
        cases = examples(db=db, _=None)
        analyst = db.execute(select(User).where(User.role == "analyst")).scalars().first()
        db.expunge(analyst)
    from app.services import investigations as svc
    step(f"Seeding {len(cases)} demo cases")
    ids = [svc.open_dispute(c["customer_id"], c["transaction_id"], c["complaint"], analyst) for c in cases]
    by_label = dict(zip([c["label"] for c in cases], ids))
    if "Duplicate charge" in by_label:
        svc.decide(by_label["Duplicate charge"], analyst, True, None, "Duplicate confirmed on statement")
    if "Forgotten purchase" in by_label:      # leaves a case waiting for the demo customer's answer
        svc.decide(by_label["Forgotten purchase"], analyst, True, None, "Ask the customer to check with family")
    if "Too late to dispute" in by_label:
        svc.decide(by_label["Too late to dispute"], analyst, True, None, "Outside the filing window; told the customer by phone")
    from app.services.notifications import dispatch_queued
    dispatch_queued(500)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="reload data and retrain even if present")
    main(ap.parse_args().reset)
