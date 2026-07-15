"""
tests/test_versioning.py — Unit tests for the versioning / ingestion logic.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.versioning import ingest_document, diff_node_across_versions, check_staleness


@pytest.fixture()
def db():
    """In-memory SQLite database for test isolation."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    from app import models  # register models
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


V1_CONTENT = """\
# CT-200 Manual

## 1. Overview

The CT-200 is a blood pressure monitor.

### 1.1 Intended Use

For adult users only.

## 2. Specifications

| Param | Value |
|---|---|
| Range | 0-299 mmHg |
"""

V2_CONTENT = """\
# CT-200 Manual

## 1. Overview

The CT-200 is a blood pressure monitor.

### 1.1 Intended Use

For adult users only. UPDATED: also approved for supervised clinical use.

## 2. Specifications

| Param | Value |
|---|---|
| Range | 0-299 mmHg |

## 3. New Section

This section is new in v2.
"""


def test_ingest_creates_document_and_version(db):
    doc, version = ingest_document(db, "CT-200", V1_CONTENT, "ct200_manual.md")
    assert doc.name == "CT-200"
    assert version.version_number == 1


def test_reingest_increments_version(db):
    _, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)
    assert v1.version_number == 1
    assert v2.version_number == 2
    assert v1.document_id == v2.document_id


def test_unchanged_node_same_hash_across_versions(db):
    """A node whose body didn't change between v1 and v2 must have the same content_hash."""
    from app import models
    doc, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)

    # "Overview" node body is unchanged
    v1_node = db.query(models.Node).filter_by(
        version_id=v1.id, logical_path="CT-200 Manual.Overview"
    ).first()
    v2_node = db.query(models.Node).filter_by(
        version_id=v2.id, logical_path="CT-200 Manual.Overview"
    ).first()

    assert v1_node is not None
    assert v2_node is not None
    assert v1_node.content_hash == v2_node.content_hash


def test_changed_node_different_hash(db):
    """A node whose body changed must have a different content_hash in v2."""
    from app import models
    doc, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)

    v1_node = db.query(models.Node).filter_by(
        version_id=v1.id, logical_path="CT-200 Manual.Overview.Intended Use"
    ).first()
    v2_node = db.query(models.Node).filter_by(
        version_id=v2.id, logical_path="CT-200 Manual.Overview.Intended Use"
    ).first()

    assert v1_node is not None
    assert v2_node is not None
    assert v1_node.content_hash != v2_node.content_hash


def test_new_node_absent_in_v1_diff(db):
    """A node added in v2 must show 'absent' for v1 in its diff."""
    from app import models
    doc, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)

    new_node = db.query(models.Node).filter_by(
        version_id=v2.id, logical_path="CT-200 Manual.New Section"
    ).first()
    assert new_node is not None

    diff = diff_node_across_versions(db, new_node.id)
    v1_entry = next(e for e in diff["versions"] if e["version_number"] == 1)
    assert v1_entry["status"] == "absent"


def test_staleness_fresh_when_unchanged(db):
    """Staleness check on an unchanged node should return 'fresh'."""
    from app import models
    doc, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)

    # Snapshot the "Overview" node from v1
    v1_node = db.query(models.Node).filter_by(
        version_id=v1.id, logical_path="CT-200 Manual.Overview"
    ).first()

    snapshots = [{"node_id": v1_node.id, "content_hash": v1_node.content_hash}]
    result = check_staleness(db, doc.id, snapshots)

    assert result[0]["status"] == "fresh"


def test_staleness_stale_when_changed(db):
    """Staleness check on a changed node should return 'stale'."""
    from app import models
    doc, v1 = ingest_document(db, "CT-200", V1_CONTENT)
    _, v2 = ingest_document(db, "CT-200", V2_CONTENT)

    v1_node = db.query(models.Node).filter_by(
        version_id=v1.id, logical_path="CT-200 Manual.Overview.Intended Use"
    ).first()

    snapshots = [{"node_id": v1_node.id, "content_hash": v1_node.content_hash}]
    result = check_staleness(db, doc.id, snapshots)

    assert result[0]["status"] == "stale"
