"""
tests/test_api.py — Integration tests for the FastAPI endpoints.

Tests the full flow: ingest → browse → select → retrieve nodes → diff.
(LLM generation tests are skipped if GROQ_API_KEY is not set.)
"""
import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

# ── Patch the database BEFORE importing the app ───────────────────────────────
TEST_DB_URL = "sqlite:///./test_ct200.db"
TEST_NOSQL  = "./test_ct200_nosql.json"
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["TINYDB_PATH"]  = TEST_NOSQL

from app.database import Base, get_db  # noqa: E402
from app.main import app               # noqa: E402
from app import models                 # noqa: E402 — ensures tables are registered

# Build a dedicated test engine + session factory
test_engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False})
Base.metadata.create_all(test_engine)
TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db

client = TestClient(app)

CT200_V1 = open("data/ct200_manual.md").read()
CT200_V2 = open("data/ct200_manual_v2.md").read()


# ── Health ────────────────────────────────────────────────────────────────────

def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ── Ingest v1 ─────────────────────────────────────────────────────────────────

def test_ingest_v1():
    r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-API-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    assert r.status_code == 201
    data = r.json()
    assert data["version"]["version_number"] == 1


def test_list_documents():
    client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-List-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    r = client.get("/api/v1/documents/")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    assert any(d["name"] == "CT-200-List-Test" for d in r.json())


def test_list_top_level_nodes():
    ingest_r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Browse-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    doc_id = ingest_r.json()["document"]["id"]

    r = client.get(f"/api/v1/documents/{doc_id}/nodes")
    assert r.status_code == 200
    nodes = r.json()
    assert len(nodes) >= 1
    # The CT-200 doc has one h1 root (the title); verify it's the title node
    headings = [n["heading"] for n in nodes]
    assert any("CardioTrack" in h or "CT-200" in h or "Manual" in h for h in headings)


def test_get_node_detail():
    ingest_r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Node-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    doc_id = ingest_r.json()["document"]["id"]
    nodes_r = client.get(f"/api/v1/documents/{doc_id}/nodes")
    first_node_id = nodes_r.json()[0]["id"]

    r = client.get(f"/api/v1/documents/nodes/{first_node_id}")
    assert r.status_code == 200
    data = r.json()
    assert "body" in data
    assert "content_hash" in data
    assert len(data["content_hash"]) == 64


def test_search_nodes():
    client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Search-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    r = client.get("/api/v1/documents/nodes/search?q=overpressure")
    assert r.status_code == 200
    results = r.json()
    assert len(results) >= 1


def test_node_diff_across_versions():
    ingest_r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Diff-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    doc_id = ingest_r.json()["document"]["id"]

    # Ingest v2
    client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Diff-Test",
        "source_filename": "ct200_manual_v2.md",
        "content": CT200_V2,
    })

    nodes_r = client.get(f"/api/v1/documents/{doc_id}/nodes?version=1")
    node_id = nodes_r.json()[0]["id"]

    r = client.get(f"/api/v1/documents/nodes/{node_id}/diff")
    assert r.status_code == 200
    diff = r.json()
    assert "versions" in diff
    assert len(diff["versions"]) == 2


# ── Selection ─────────────────────────────────────────────────────────────────

def test_create_and_retrieve_selection():
    ingest_r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Sel-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    doc_id = ingest_r.json()["document"]["id"]
    nodes_r = client.get(f"/api/v1/documents/{doc_id}/nodes")
    node_id = nodes_r.json()[0]["id"]

    sel_r = client.post("/api/v1/selections/", json={
        "name": "Test Selection",
        "node_ids": [node_id],
    })
    assert sel_r.status_code == 201
    sel_id = sel_r.json()["id"]

    get_r = client.get(f"/api/v1/selections/{sel_id}")
    assert get_r.status_code == 200
    assert get_r.json()["name"] == "Test Selection"
    assert len(get_r.json()["nodes"]) == 1


def test_invalid_node_id_returns_404():
    sel_r = client.post("/api/v1/selections/", json={
        "name": "Bad Selection",
        "node_ids": ["nonexistent-uuid-1234"],
    })
    assert sel_r.status_code == 404


def test_versions_list():
    ingest_r = client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Ver-Test",
        "source_filename": "ct200_manual.md",
        "content": CT200_V1,
    })
    doc_id = ingest_r.json()["document"]["id"]
    client.post("/api/v1/documents/ingest", json={
        "document_name": "CT-200-Ver-Test",
        "source_filename": "ct200_manual_v2.md",
        "content": CT200_V2,
    })
    r = client.get(f"/api/v1/documents/{doc_id}/versions")
    assert r.status_code == 200
    versions = r.json()
    assert len(versions) == 2
    assert versions[0]["version_number"] == 1
    assert versions[1]["version_number"] == 2


# ── Cleanup ───────────────────────────────────────────────────────────────────

def teardown_module(module):
    """Remove test DB files."""
    Base.metadata.drop_all(test_engine)
    for f in [TEST_DB_URL.replace("sqlite:///", ""), TEST_NOSQL]:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
