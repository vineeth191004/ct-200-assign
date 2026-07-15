"""
app/routers/generations.py — LLM Generation + Retrieval API

Endpoints:
  POST /api/v1/generations/                    Generate QA test cases from a selection
  GET  /api/v1/generations/{generation_id}     Retrieve generation + staleness check
  GET  /api/v1/generations/by-selection/{id}   Retrieve by selection ID
  GET  /api/v1/generations/by-node/{node_id}   Retrieve all generations touching a node
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas, nosql
from app.llm import generate_test_cases, make_selection_fingerprint
from app.versioning import check_staleness

router = APIRouter(prefix="/api/v1/generations", tags=["Generations"])


def _resolve_document_id(selection: models.Selection, db: Session) -> str:
    """Get the document_id from the first node of the selection."""
    if not selection.selection_nodes:
        raise HTTPException(status_code=400, detail="Selection has no nodes")
    first_node = selection.selection_nodes[0].node
    version = db.query(models.DocumentVersion).filter_by(id=first_node.version_id).first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found for node")
    return version.document_id


def _build_node_snapshots(selection: models.Selection) -> list[dict]:
    """Build node snapshot dicts from a selection's pinned nodes."""
    return [
        {
            "node_id": sn.node.id,
            "content_hash": sn.node.content_hash,
            "heading": sn.node.heading,
            "body": sn.node.body,
        }
        for sn in selection.selection_nodes
    ]


def _enrich_with_staleness(record: dict, db: Session) -> schemas.GenerationOut:
    """Add staleness information to a generation record at retrieval time."""
    document_id = record.get("document_id", "")
    staleness = []

    if document_id and record.get("node_snapshots"):
        snap_for_check = [
            {
                "node_id": s["node_id"],
                "content_hash": s["content_hash"],
            }
            for s in record["node_snapshots"]
        ]
        staleness_raw = check_staleness(db, document_id, snap_for_check)
        staleness = [
            schemas.StalenessEntry(
                node_id=s["node_id"],
                logical_path=s.get("logical_path"),
                original_hash=s["content_hash"],
                current_hash=s.get("current_hash"),
                status=s["status"],
                current_body_preview=s.get("current_body_preview"),
            )
            for s in staleness_raw
        ]

    return schemas.GenerationOut(
        generation_id=record["generation_id"],
        selection_id=record["selection_id"],
        document_id=record.get("document_id", ""),
        status=record.get("status", "unknown"),
        test_cases=record.get("test_cases", []),
        llm_model=record.get("llm_model", ""),
        created_at=record.get("created_at", ""),
        error_message=record.get("error_message"),
        deduplicated=record.get("deduplicated", False),
        staleness=staleness if staleness else None,
    )


# ── Generate ──────────────────────────────────────────────────────────────────

@router.post("/", response_model=schemas.GenerationOut, status_code=201)
def generate(body: schemas.GenerationRequest, db: Session = Depends(get_db)):
    """
    Generate 3–5 QA test cases for the nodes in a selection.

    Deduplication policy: if the same set of node IDs was already submitted
    (same selection fingerprint), returns the existing generation unless
    force_regenerate=True. This avoids redundant LLM calls.
    """
    selection = db.query(models.Selection).filter_by(id=body.selection_id).first()
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")

    document_id = _resolve_document_id(selection, db)
    node_ids = [sn.node_id for sn in selection.selection_nodes]
    fingerprint = make_selection_fingerprint(node_ids)

    # If force_regenerate, temporarily mutate the fingerprint to bypass dedup
    if body.force_regenerate:
        import uuid
        effective_fingerprint = str(uuid.uuid4())  # unique → no dedup match
    else:
        effective_fingerprint = fingerprint

    node_snapshots = _build_node_snapshots(selection)

    result = generate_test_cases(
        node_snapshots=node_snapshots,
        selection_id=selection.id,
        document_id=document_id,
        selection_fingerprint=effective_fingerprint,
    )

    record = result["record"]
    record["deduplicated"] = result["deduplicated"]
    return _enrich_with_staleness(record, db)


# ── Retrieve by generation ID ─────────────────────────────────────────────────

@router.get("/by-selection/{selection_id}", response_model=list[schemas.GenerationOut])
def get_by_selection(selection_id: str, db: Session = Depends(get_db)):
    """Retrieve all generations for a given selection ID, with staleness."""
    records = nosql.find_by_selection_id(selection_id)
    return [_enrich_with_staleness(r, db) for r in records]


@router.get("/by-node/{node_id}", response_model=list[schemas.GenerationOut])
def get_by_node(node_id: str, db: Session = Depends(get_db)):
    """Retrieve all generations that include a given node, with staleness."""
    records = nosql.find_by_node_id(node_id)
    return [_enrich_with_staleness(r, db) for r in records]


@router.get("/{generation_id}", response_model=schemas.GenerationOut)
def get_generation(generation_id: str, db: Session = Depends(get_db)):
    """
    Retrieve a generation by ID. Staleness is computed at retrieval time
    by comparing stored content hashes against the current latest version.
    """
    record = nosql.find_by_generation_id(generation_id)
    if not record:
        raise HTTPException(status_code=404, detail="Generation not found")
    return _enrich_with_staleness(record, db)
