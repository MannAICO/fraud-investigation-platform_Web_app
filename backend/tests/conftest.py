"""Tests run against a real PostgreSQL database (with pgvector), bootstrapped once per session.

Set TEST_DATABASE_URL to point somewhere else; by default a local database called fraud_test is used.
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/fraud_test")
os.environ["OPENAI_API_KEY"] = ""          # tests always run offline
os.environ.setdefault("JWT_SECRET", "test-secret-that-is-long-enough-for-hs256-0123")


@pytest.fixture(scope="session", autouse=True)
def database():
    from scripts.bootstrap import main as bootstrap
    bootstrap()
    yield


@pytest.fixture(scope="session")
def client(database):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def login(client, role: str) -> dict:
    r = client.post("/api/auth/login", json={"email": f"{role}@demo.bank", "password": "demo1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="session")
def analyst(client):
    return login(client, "analyst")


@pytest.fixture(scope="session")
def auditor(client):
    return login(client, "auditor")


@pytest.fixture(scope="session")
def admin(client):
    return login(client, "admin")
