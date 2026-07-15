"""
app/schemas.py — Pydantic request/response schemas for all API endpoints.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


# ── Document / Version ────────────────────────────────────────────────────────

class IngestRequest(BaseModel):
    document_name: str = Field(..., description="Logical name of the document (e.g. 'CT-200 Manual')")
    source_filename: str = Field("", description="Optional original filename for traceability")
    content: str = Field(..., description="Full markdown content of the document")


class DocumentOut(BaseModel):
    id: str
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class VersionOut(BaseModel):
    id: str
    document_id: str
    version_number: int
    ingested_at: datetime
    source_filename: Optional[str]

    model_config = {"from_attributes": True}


class IngestResponse(BaseModel):
    document: DocumentOut
    version: VersionOut


# ── Node ──────────────────────────────────────────────────────────────────────

class NodeSummary(BaseModel):
    id: str
    heading: str
    level: int
    content_hash: str
    logical_path: str
    position: int
    has_children: bool

    model_config = {"from_attributes": True}


class NodeDetail(BaseModel):
    id: str
    heading: str
    level: int
    body: str
    content_hash: str
    logical_path: str
    parent_id: Optional[str]
    position: int
    version_id: str
    children: list[NodeSummary] = []

    model_config = {"from_attributes": True}


class DiffVersionEntry(BaseModel):
    version_number: int
    node_id: Optional[str]
    content_hash: Optional[str]
    status: str  # "added" | "unchanged" | "changed" | "absent"
    heading: Optional[str] = None
    body_preview: Optional[str] = None


class NodeDiffResponse(BaseModel):
    logical_path: str
    versions: list[DiffVersionEntry]


# ── Selection ─────────────────────────────────────────────────────────────────

class SelectionCreateRequest(BaseModel):
    name: str = Field(..., description="Human-readable name for this selection")
    node_ids: list[str] = Field(..., min_length=1, description="List of node IDs to include (version-pinned)")


class SelectionNodeOut(BaseModel):
    node_id: str
    heading: str
    version_number: int
    content_hash: str
    logical_path: str

    model_config = {"from_attributes": True}


class SelectionOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    node_set_hash: str
    nodes: list[SelectionNodeOut] = []

    model_config = {"from_attributes": True}


# ── Generation ────────────────────────────────────────────────────────────────

class GenerationRequest(BaseModel):
    selection_id: str = Field(..., description="ID of the selection to generate test cases from")
    force_regenerate: bool = Field(
        False,
        description="If True, bypass deduplication and always call the LLM"
    )


class StalenessEntry(BaseModel):
    node_id: str
    logical_path: Optional[str]
    original_hash: str
    current_hash: Optional[str]
    status: str  # "fresh" | "stale" | "node_deleted"
    current_body_preview: Optional[str] = None


class GenerationOut(BaseModel):
    generation_id: str
    selection_id: str
    document_id: str
    status: str
    test_cases: list[dict]
    llm_model: str
    created_at: str
    error_message: Optional[str] = None
    deduplicated: bool = False
    staleness: Optional[list[StalenessEntry]] = None
