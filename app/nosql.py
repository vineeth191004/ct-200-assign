"""
app/nosql.py — TinyDB wrapper for storing LLM-generated output.

Why TinyDB instead of MongoDB:
  MongoDB Atlas requires a network connection and account setup, making the
  project non-self-contained for evaluation. TinyDB is a pure-Python, file-based
  JSON store that fulfills the NoSQL requirement with zero external dependencies.
  The data model is identical to what MongoDB would store; swapping to MongoDB
  would require only replacing TinyDB calls with PyMongo equivalents.

Schema of each generation document:
{
  "generation_id": str (UUID),
  "selection_id": str,
  "document_id": str,
  "node_snapshots": [
    {"node_id": str, "content_hash": str, "heading": str, "body": str}
  ],
  "test_cases": [
    {"id": str, "title": str, "steps": [str], "expected_result": str,
     "section_reference": str, "priority": str}
  ],
  "prompt_used": str,
  "llm_model": str,
  "created_at": str (ISO-8601),
  "status": "success" | "partial" | "error",
  "error_message": str | None,
  "selection_fingerprint": str   -- hash of sorted node IDs, for deduplication
}
"""
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tinydb import TinyDB, Query

from app.config import settings

_db: TinyDB | None = None


def _get_db() -> TinyDB:
    global _db
    if _db is None:
        _db = TinyDB(settings.TINYDB_PATH, indent=2, ensure_ascii=False)
    return _db


def _table():
    return _get_db().table("generations")


def insert_generation(record: dict) -> dict:
    """Insert a new generation record and return it with its generation_id."""
    if "generation_id" not in record:
        record["generation_id"] = str(uuid.uuid4())
    if "created_at" not in record:
        record["created_at"] = datetime.now(timezone.utc).isoformat()
    _table().insert(record)
    return record


def find_by_generation_id(generation_id: str) -> dict | None:
    G = Query()
    results = _table().search(G.generation_id == generation_id)
    return results[0] if results else None


def find_by_selection_id(selection_id: str) -> list[dict]:
    G = Query()
    return _table().search(G.selection_id == selection_id)


def find_by_node_id(node_id: str) -> list[dict]:
    """Return all generations that include the given node_id in their snapshots."""
    G = Query()
    return _table().search(
        G.node_snapshots.any(Query().node_id == node_id)
    )


def find_by_fingerprint(fingerprint: str) -> dict | None:
    """Used for deduplication: find an existing generation with the same selection fingerprint."""
    G = Query()
    results = _table().search(G.selection_fingerprint == fingerprint)
    return results[0] if results else None


def all_generations() -> list[dict]:
    return _table().all()
