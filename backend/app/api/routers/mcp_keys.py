"""Personal access keys that connect an AI assistant (Claude, via MCP) to the platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db.models import McpKey, User
from ...db.session import get_db
from ...security.auth import require
from ...services import mcp_keys

router = APIRouter(prefix="/api/mcp")
STAFF = require("analyst", "auditor", "admin")


class KeyIn(BaseModel):
    name: str = Field("Claude", max_length=60)


@router.get("/keys")
def list_keys(db: Session = Depends(get_db), user: User = Depends(STAFF)) -> dict:
    keys = db.execute(select(McpKey).where(McpKey.user_id == user.id).order_by(McpKey.id.desc())).scalars()
    return {"endpoint": f"{settings.public_url}/mcp", "can_suggest": user.role in ("analyst", "admin"),
            "keys": [mcp_keys.public(k) for k in keys]}


@router.post("/keys")
def create_key(body: KeyIn, db: Session = Depends(get_db), user: User = Depends(STAFF)) -> dict:
    try:
        k, key = mcp_keys.create(db, user, body.name)
    except mcp_keys.KeyError_ as e:
        raise HTTPException(409, str(e))
    db.commit()
    return {**mcp_keys.public(k), "key": key, "endpoint": f"{settings.public_url}/mcp"}


@router.delete("/keys/{key_id}")
def revoke_key(key_id: int, db: Session = Depends(get_db), user: User = Depends(STAFF)) -> dict:
    try:
        k = mcp_keys.revoke(db, user, key_id)
    except mcp_keys.KeyError_ as e:
        raise HTTPException(404, str(e))
    db.commit()
    return mcp_keys.public(k)
