"""
app/versioning.py — Document version matching, ingestion, and diff logic.

Version-matching strategy: PATH-BASED
--------------------------------------
When re-ingesting a document as v2, we compare nodes by their logical_path
(see parser.py). A logical_path is the dot-joined chain of (de-numbered)
heading titles from root to the node.

Why path-based, not hash-based or fuzzy:
- Hash-based alone can't detect "same node, changed body" — it would only
  say "no match" for any changed node, making it impossible to flag staleness
  on a specific node.
- Fuzzy title matching (e.g. edit distance) adds false positives when sections
  are genuinely renamed; path-based is explicit and auditable.

Known failure modes (documented per assignment):
1. If a section is genuinely renamed (e.g. "Device Overview" → "Product Overview"),
   path-based matching treats it as a deleted + new node pair. The old node's
   generation would show node_deleted staleness, not stale.
2. If two sibling sections have the same de-numbered title (e.g., both named
   "Safety Information" at the same level), only the first match is used; the
   second is treated as a new node. We detect this in tests.
3. Numbering-only changes (3.1 → 3.2) are ignored by design (de-numbering step).
"""
import hashlib
from sqlalchemy.orm import Session

from app import models
from app.parser import ParsedNode, parse_markdown


# ── Ingestion ────────────────────────────────────────────────────────────────

def ingest_document(
    db: Session,
    document_name: str,
    content: str,
    source_filename: str = "",
) -> tuple[models.Document, models.DocumentVersion]:
    """
    Parse `content` and persist it as a new version under `document_name`.

    - If no Document with this name exists, creates one.
    - Assigns version_number = max(existing) + 1 (or 1 if first).
    - Persists all parsed nodes.
    Returns (Document, DocumentVersion).
    """
    # Get or create the Document
    doc = db.query(models.Document).filter_by(name=document_name).first()
    if doc is None:
        doc = models.Document(name=document_name)
        db.add(doc)
        db.flush()  # get doc.id without commit

    # Determine next version number
    existing_versions = (
        db.query(models.DocumentVersion)
        .filter_by(document_id=doc.id)
        .order_by(models.DocumentVersion.version_number.desc())
        .first()
    )
    next_version = (existing_versions.version_number + 1) if existing_versions else 1

    version = models.DocumentVersion(
        document_id=doc.id,
        version_number=next_version,
        source_filename=source_filename,
    )
    db.add(version)
    db.flush()

    # Parse and persist nodes
    parsed_nodes = parse_markdown(content)
    _persist_nodes(db, version.id, parsed_nodes)

    db.commit()
    db.refresh(doc)
    db.refresh(version)
    return doc, version


def _persist_nodes(db: Session, version_id: str, nodes: list[ParsedNode]):
    """Insert all ParsedNode objects into the DB under the given version."""
    # We insert in document order; parent rows are guaranteed to be inserted
    # before their children because parse_markdown returns them in document order
    # and parents always appear before children in a top-down parse.
    for node in nodes:
        db_node = models.Node(
            id=node.id,
            version_id=version_id,
            heading=node.heading,
            level=node.level,
            body=node.body,
            content_hash=node.content_hash,
            parent_id=node.parent_id,
            logical_path=node.logical_path,
            position=node.position,
        )
        db.add(db_node)
    db.flush()


# ── Diff / change detection ───────────────────────────────────────────────────

def diff_node_across_versions(
    db: Session,
    node_id: str,
) -> dict:
    """
    Given a node ID (from any version), find the same logical node in all
    versions of the same document and return a diff summary.

    Returns a dict with:
      - logical_path: str
      - versions: list of {version_number, node_id, content_hash, status}
        where status is "unchanged" | "changed" | "added" | "removed"
    """
    node = db.query(models.Node).filter_by(id=node_id).first()
    if node is None:
        return {}

    version = db.query(models.DocumentVersion).filter_by(id=node.version_id).first()
    document_id = version.document_id
    logical_path = node.logical_path

    all_versions = (
        db.query(models.DocumentVersion)
        .filter_by(document_id=document_id)
        .order_by(models.DocumentVersion.version_number)
        .all()
    )

    # For each version, find a node with this logical_path
    results = []
    prev_hash = None
    for v in all_versions:
        matched = (
            db.query(models.Node)
            .filter_by(version_id=v.id, logical_path=logical_path)
            .first()
        )
        if matched is None:
            results.append({
                "version_number": v.version_number,
                "node_id": None,
                "content_hash": None,
                "status": "absent",
            })
        else:
            if prev_hash is None:
                status = "added"
            elif matched.content_hash == prev_hash:
                status = "unchanged"
            else:
                status = "changed"
            prev_hash = matched.content_hash
            results.append({
                "version_number": v.version_number,
                "node_id": matched.id,
                "content_hash": matched.content_hash,
                "status": status,
                "heading": matched.heading,
                "body_preview": matched.body[:200] + "..." if len(matched.body) > 200 else matched.body,
            })

    return {"logical_path": logical_path, "versions": results}


# ── Staleness check ───────────────────────────────────────────────────────────

def check_staleness(
    db: Session,
    document_id: str,
    node_snapshots: list[dict],
) -> list[dict]:
    """
    For each node snapshot (node_id + content_hash stored at generation time),
    find the current latest version's equivalent node and compare hashes.

    Returns a list of per-node staleness records:
      {node_id, logical_path, original_hash, current_hash, status}
      where status is: "fresh" | "stale" | "node_deleted"

    Limitation documented: hash comparison is binary — a one-word change
    triggers "stale" identically to a changed safety-critical threshold.
    Semantic diff would require an LLM call and is out of scope.
    """
    # Get the latest version of this document
    latest_version = (
        db.query(models.DocumentVersion)
        .filter_by(document_id=document_id)
        .order_by(models.DocumentVersion.version_number.desc())
        .first()
    )
    if latest_version is None:
        return []

    results = []
    for snap in node_snapshots:
        orig_node = db.query(models.Node).filter_by(id=snap["node_id"]).first()
        if orig_node is None:
            results.append({
                **snap,
                "status": "node_deleted",
                "current_hash": None,
            })
            continue

        logical_path = orig_node.logical_path
        current_node = (
            db.query(models.Node)
            .filter_by(version_id=latest_version.id, logical_path=logical_path)
            .first()
        )

        if current_node is None:
            results.append({
                **snap,
                "logical_path": logical_path,
                "status": "node_deleted",
                "current_hash": None,
            })
        elif current_node.content_hash == snap["content_hash"]:
            results.append({
                **snap,
                "logical_path": logical_path,
                "status": "fresh",
                "current_hash": current_node.content_hash,
            })
        else:
            results.append({
                **snap,
                "logical_path": logical_path,
                "status": "stale",
                "current_hash": current_node.content_hash,
                "current_body_preview": current_node.body[:300],
            })

    return results
