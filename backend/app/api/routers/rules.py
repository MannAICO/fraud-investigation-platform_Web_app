"""Fraud rule tester routes: field catalogue, run a backtest, and the history of past tests."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db.models import RuleTest, User
from ...db.session import get_db
from ...rules import tester
from ...security.auth import require
from ...services import audit

router = APIRouter(prefix="/api/rules")
STAFF = require("analyst", "auditor", "admin")
RUNNER = require("analyst", "admin")
WINDOWS = (7, 14, 30, 60, 90)


@router.get("/fields")
def fields(_: User = Depends(STAFF)) -> dict:
    return {"fields": tester.FIELDS, "presets": tester.PRESETS, "windows": WINDOWS, "default_window": 30,
            "max_conditions": tester.MAX_CONDITIONS}


class TestIn(BaseModel):
    name: str = Field("Untitled rule", max_length=80)
    match: str = "all"
    conditions: list[dict[str, Any]] = Field(default_factory=list, max_length=tester.MAX_CONDITIONS)
    window_days: int = 30


@router.post("/test")
def run_test(body: TestIn, db: Session = Depends(get_db), user: User = Depends(RUNNER)) -> dict:
    if body.window_days not in WINDOWS:
        raise HTTPException(422, f"Window must be one of {WINDOWS} days")
    try:
        rule = tester.validate(body.model_dump())
        result = tester.evaluate(rule, body.window_days)
    except tester.RuleError as e:
        raise HTTPException(422, str(e))
    r = result["rule_results"]
    summary = {"fraud_caught": r["fraud_caught"], "fraud_total": result["window"]["fraud"], "recall": r["recall"],
               "precision": r["precision"], "good_blocked": r["good_blocked"],
               "extra_fraud_caught": result["added_by_rule"]["extra_fraud_caught"],
               "extra_good_blocked": result["added_by_rule"]["extra_good_blocked"],
               "verdict": result["verdict"]["level"]}
    row = RuleTest(name=rule["name"], rule=rule, window_days=body.window_days, model_version=result["model"]["version"],
                   summary=summary, result=result, created_by=user.id)
    db.add(row)
    db.flush()
    audit.record(db, user.id, "rule.tested", "rule_test", str(row.id),
                 {"rule": result["description"], "window_days": body.window_days, **summary})
    db.commit()
    return {"id": row.id, **result}


@router.get("/tests")
def history(db: Session = Depends(get_db), _: User = Depends(STAFF)) -> list[dict]:
    rows = db.execute(select(RuleTest, User.name).join(User, User.id == RuleTest.created_by)
                      .order_by(RuleTest.id.desc()).limit(50)).all()
    return [{"id": t.id, "name": t.name, "description": tester.describe(t.rule), "window_days": t.window_days,
             "summary": t.summary, "by": name, "at": t.created_at.isoformat()} for t, name in rows]


@router.get("/tests/{test_id}")
def one(test_id: int, db: Session = Depends(get_db), _: User = Depends(STAFF)) -> dict:
    t = db.get(RuleTest, test_id)
    if not t:
        raise HTTPException(404, "Test not found")
    return {"id": t.id, "by": t.created_by, "at": t.created_at.isoformat(), **t.result}
