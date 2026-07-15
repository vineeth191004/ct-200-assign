"""
app/routers/selections.py — Selection API

Endpoints:
  POST /api/v1/selections/          Create a version-pinned selection
  GET  /api/v1/selections/{id}      Retrieve a selection with node details
"""
import hashlib
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app import models, schemas

router = APIRouter(prefix="/api/v1/selections", tags=["Selections"])


def _node_set_hash(node_ids: list[str]) -> str:
    """Deterministic fingerprint for a set of node IDs (order-independent)."""
    joined = ",".join(sorted(node_ids))
    return hashlib.sha256(joined.encode()).hexdigest()


@router.post("/", response_model=schemas.SelectionOut, status_code=201)
def create_selection(body: schemas.SelectionCreateRequest, db: Session = Depends(get_db)):
    """
    Create a named, version-pinned selection from a list of node IDs.

    The selection records the exact node rows (and thus exact version + text)
    at creation time. If the document is re-ingested later, this selection still
    resolves to the original text by querying the pinned node IDs directly.
    """
    # Validate all node IDs exist
    nodes = db.query(models.Node).filter(models.Node.id.in_(body.node_ids)).all()
    if len(nodes) != len(body.node_ids):
        found_ids = {n.id for n in nodes}
        missing = [nid for nid in body.node_ids if nid not in found_ids]
        raise HTTPException(status_code=404, detail=f"Node IDs not found: {missing}")

    node_hash = _node_set_hash(body.node_ids)

    selection = models.Selection(
        name=body.name,
        node_set_hash=node_hash,
    )
    db.add(selection)
    db.flush()

    for node in nodes:
        sn = models.SelectionNode(selection_id=selection.id, node_id=node.id)
        db.add(sn)

    db.commit()
    db.refresh(selection)
    return _build_selection_out(selection, db)


@router.get("/{selection_id}", response_model=schemas.SelectionOut)
def get_selection(selection_id: str, db: Session = Depends(get_db)):
    selection = db.query(models.Selection).filter_by(id=selection_id).first()
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")
    return _build_selection_out(selection, db)


def _build_selection_out(selection: models.Selection, db: Session) -> schemas.SelectionOut:
    node_outs = []
    for sn in selection.selection_nodes:
        n = sn.node
        # Get the version number for this node
        version = db.query(models.DocumentVersion).filter_by(id=n.version_id).first()
        node_outs.append(
            schemas.SelectionNodeOut(
                node_id=n.id,
                heading=n.heading,
                version_number=version.version_number if version else -1,
                content_hash=n.content_hash,
                logical_path=n.logical_path,
            )
        )
    return schemas.SelectionOut(
        id=selection.id,
        name=selection.name,
        created_at=selection.created_at,
        node_set_hash=selection.node_set_hash,
        nodes=node_outs,
    )
