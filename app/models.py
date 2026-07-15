"""
app/models.py — SQLAlchemy ORM models for the relational (SQLite) store.

Tables:
  Document        — a named logical document (e.g. "CT-200 Manual")
  DocumentVersion — one ingested version of a Document
  Node            — a single heading/section node in a specific version's tree
  Selection       — a named, version-pinned set of node references
  SelectionNode   — join table pinning a Selection to specific Node rows
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Integer, Text, ForeignKey, DateTime, UniqueConstraint
)
from sqlalchemy.orm import relationship

from app.database import Base


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Document(Base):
    __tablename__ = "documents"

    id = Column(String, primary_key=True, default=_new_uuid)
    name = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime, default=_now)

    versions = relationship("DocumentVersion", back_populates="document", order_by="DocumentVersion.version_number")


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id = Column(String, primary_key=True, default=_new_uuid)
    document_id = Column(String, ForeignKey("documents.id"), nullable=False)
    version_number = Column(Integer, nullable=False)
    ingested_at = Column(DateTime, default=_now)
    source_filename = Column(String, nullable=True)

    document = relationship("Document", back_populates="versions")
    nodes = relationship("Node", back_populates="version", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("document_id", "version_number", name="uq_doc_version"),
    )


class Node(Base):
    """
    One section/heading node within a document version.

    logical_path: a dot-joined string of heading titles from root to this node
                  (e.g. "Device Overview.Intended Use"). Used to match nodes
                  across versions for versioning / staleness detection.

    content_hash: SHA-256 of the node's body text. If this changes between
                  versions for the same logical_path, the node is flagged as changed.
    """
    __tablename__ = "nodes"

    id = Column(String, primary_key=True, default=_new_uuid)
    version_id = Column(String, ForeignKey("document_versions.id"), nullable=False)
    heading = Column(String, nullable=False)
    level = Column(Integer, nullable=False)          # ATX heading depth: 1-6
    body = Column(Text, nullable=False, default="")  # raw text under this heading
    parent_id = Column(String, ForeignKey("nodes.id"), nullable=True)
    content_hash = Column(String, nullable=False)    # SHA-256 of body
    logical_path = Column(String, nullable=False)    # for cross-version matching
    position = Column(Integer, nullable=False, default=0)  # order among siblings

    version = relationship("DocumentVersion", back_populates="nodes")

    # Adjacency list: self-referential parent ↔ children
    children = relationship(
        "Node",
        back_populates="parent",
        foreign_keys="[Node.parent_id]",
        order_by="Node.position",
    )
    parent = relationship(
        "Node",
        back_populates="children",
        foreign_keys="[Node.parent_id]",
        remote_side="Node.id",
    )

    selection_nodes = relationship("SelectionNode", back_populates="node")


class Selection(Base):
    """
    A named collection of version-pinned Node references.

    A Selection stores exactly which node IDs (and therefore which version's
    text) were selected at creation time. If the document is re-ingested, the
    selection still resolves to the original text via those pinned node IDs.
    """
    __tablename__ = "selections"

    id = Column(String, primary_key=True, default=_new_uuid)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=_now)

    # Fingerprint: sorted, joined node IDs hash — used for deduplication
    node_set_hash = Column(String, nullable=False)

    selection_nodes = relationship("SelectionNode", back_populates="selection", cascade="all, delete-orphan")


class SelectionNode(Base):
    """Version-pinned join between a Selection and a Node."""
    __tablename__ = "selection_nodes"

    id = Column(String, primary_key=True, default=_new_uuid)
    selection_id = Column(String, ForeignKey("selections.id"), nullable=False)
    node_id = Column(String, ForeignKey("nodes.id"), nullable=False)

    selection = relationship("Selection", back_populates="selection_nodes")
    node = relationship("Node", back_populates="selection_nodes")
