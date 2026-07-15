"""
app/routers/documents.py — Browse API

Endpoints:
  POST /api/v1/documents/ingest           Ingest a document version
  GET  /api/v1/documents/                 List all documents
  GET  /api/v1/documents/{doc_id}/versions
  GET  /api/v1/documents/{doc_id}/nodes   Top-level sections (version param)
  GET  /api/v1/documents/nodes/{node_id}  Node detail + children
  GET  /api/v1/documents/nodes/search     Search across headings/body text
  GET  /api/v1/documents/nodes/{node_id}/diff  Diff across versions
"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app import models
from app import schemas
from app.versioning import ingest_document, diff_node_across_versions

router = APIRouter(prefix="/api/v1/documents", tags=["Documents"])


# ── Ingest ────────────────────────────────────────────────────────────────────

@router.post("/ingest", response_model=schemas.IngestResponse, status_code=201)
def ingest(body: schemas.IngestRequest, db: Session = Depends(get_db)):
    """
    Parse and persist a markdown document as a new version.
    Re-ingesting the same document_name increments the version number.
    """
    doc, version = ingest_document(
        db=db,
        document_name=body.document_name,
        content=body.content,
        source_filename=body.source_filename,
    )
    return schemas.IngestResponse(
        document=schemas.DocumentOut.model_validate(doc),
        version=schemas.VersionOut.model_validate(version),
    )


# ── Documents list ────────────────────────────────────────────────────────────

@router.get("/", response_model=list[schemas.DocumentOut])
def list_documents(db: Session = Depends(get_db)):
    return db.query(models.Document).order_by(models.Document.created_at).all()


# ── Versions list ─────────────────────────────────────────────────────────────

@router.get("/{doc_id}/versions", response_model=list[schemas.VersionOut])
def list_versions(doc_id: str, db: Session = Depends(get_db)):
    doc = db.query(models.Document).filter_by(id=doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc.versions


# ── Top-level sections ────────────────────────────────────────────────────────

@router.get("/{doc_id}/nodes", response_model=list[schemas.NodeSummary])
def list_top_level_nodes(
    doc_id: str,
    version: Optional[int] = Query(None, description="Version number; defaults to latest"),
    db: Session = Depends(get_db),
):
    """Return top-level (level-1) sections of a document version."""
    doc = db.query(models.Document).filter_by(id=doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    if version is None:
        dv = (
            db.query(models.DocumentVersion)
            .filter_by(document_id=doc_id)
            .order_by(models.DocumentVersion.version_number.desc())
            .first()
        )
    else:
        dv = (
            db.query(models.DocumentVersion)
            .filter_by(document_id=doc_id, version_number=version)
            .first()
        )

    if not dv:
        raise HTTPException(status_code=404, detail="Version not found")

    nodes = (
        db.query(models.Node)
        .filter_by(version_id=dv.id, parent_id=None)
        .order_by(models.Node.position)
        .all()
    )
    return [
        schemas.NodeSummary(
            id=n.id,
            heading=n.heading,
            level=n.level,
            content_hash=n.content_hash,
            logical_path=n.logical_path,
            position=n.position,
            has_children=len(n.children) > 0,
        )
        for n in nodes
    ]


# ── Node detail ───────────────────────────────────────────────────────────────

@router.get("/nodes/search", response_model=list[schemas.NodeSummary])
def search_nodes(
    q: str = Query(..., description="Search string to match in heading or body"),
    doc_id: Optional[str] = Query(None),
    version: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    """Search nodes by heading or body text. Optionally scoped to a document/version."""
    query = db.query(models.Node)

    if doc_id or version is not None:
        dv_query = db.query(models.DocumentVersion)
        if doc_id:
            dv_query = dv_query.filter_by(document_id=doc_id)
        if version is not None:
            dv_query = dv_query.filter_by(version_number=version)
        else:
            # latest per document
            dv_query = dv_query.order_by(models.DocumentVersion.version_number.desc())
        dv = dv_query.first()
        if dv:
            query = query.filter_by(version_id=dv.id)

    term = f"%{q}%"
    nodes = query.filter(
        (models.Node.heading.ilike(term)) | (models.Node.body.ilike(term))
    ).all()

    return [
        schemas.NodeSummary(
            id=n.id,
            heading=n.heading,
            level=n.level,
            content_hash=n.content_hash,
            logical_path=n.logical_path,
            position=n.position,
            has_children=len(n.children) > 0,
        )
        for n in nodes
    ]


@router.get("/nodes/{node_id}", response_model=schemas.NodeDetail)
def get_node(node_id: str, db: Session = Depends(get_db)):
    """Return full detail of a node including body, hash, and direct children."""
    node = db.query(models.Node).filter_by(id=node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    children = [
        schemas.NodeSummary(
            id=c.id,
            heading=c.heading,
            level=c.level,
            content_hash=c.content_hash,
            logical_path=c.logical_path,
            position=c.position,
            has_children=len(c.children) > 0,
        )
        for c in sorted(node.children, key=lambda x: x.position)
    ]

    return schemas.NodeDetail(
        id=node.id,
        heading=node.heading,
        level=node.level,
        body=node.body,
        content_hash=node.content_hash,
        logical_path=node.logical_path,
        parent_id=node.parent_id,
        position=node.position,
        version_id=node.version_id,
        children=children,
    )


# ── Diff ─────────────────────────────────────────────────────────────────────

@router.get("/nodes/{node_id}/diff", response_model=schemas.NodeDiffResponse)
def diff_node(node_id: str, db: Session = Depends(get_db)):
    """
    Compare this node across all document versions.
    Returns per-version status: added | unchanged | changed | absent.
    """
    node = db.query(models.Node).filter_by(id=node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    version = db.query(models.DocumentVersion).filter_by(id=node.version_id).first()
    result = diff_node_across_versions(db, node_id)
    if not result:
        raise HTTPException(status_code=404, detail="Could not compute diff")

    return schemas.NodeDiffResponse(
        logical_path=result["logical_path"],
        versions=[schemas.DiffVersionEntry(**v) for v in result["versions"]],
    )
