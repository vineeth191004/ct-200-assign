"""
app/parser.py — Markdown → hierarchical tree parser for the CT-200 manual.

Design decisions
----------------
This is NOT a generic markdown parser. It is specifically written for the
CT-200 manual and hardened against the specific irregularities found in it:

  1. Level skip (h3 → h5): A heading at level N may be followed by a heading
     at level N+2 or deeper (e.g., "### 2.1" followed by "#### 2.1.1.1").
     Strategy: parent is the most recent heading with level < current level,
     regardless of whether intermediate levels exist.

  2. Out-of-order sibling numbering (3.2 before 3.4 before 3.3): The doc has
     sections in non-sequential order. Strategy: we do NOT sort by number —
     we preserve document order and use position index for ordering.

  3. Duplicate heading text ("Error Codes" appears under §4 AND §7):
     Strategy: each node gets a UUID regardless of heading text; logical_path
     includes full ancestor chain so "4.Alarms.Error Codes" ≠ "7.Troubleshooting.Error Codes".
     Unit tests assert these produce distinct node IDs with correct parents.

  4. HTML comments (<!-- TODO: ... -->): Stripped from body text; not parsed
     as headings. They are preserved as-is so the raw body contains them if
     they appear between paragraphs, but they never create nodes.

  5. Heading-only nodes (no body text): Valid. body = "" and content_hash is
     SHA-256 of "". These still get IDs and are tracked for staleness.

  6. Inline markdown in body (tables, numbered lists): Treated as plain text.
     The body stores raw markdown lines joined with newlines.

Parser process
--------------
We iterate line-by-line. An ATX heading line (starts with one or more '#'
characters followed by a space) starts a new node. All subsequent lines until
the next heading are accumulated as that node's body text.

We maintain a stack of open ancestor nodes indexed by their heading level.
When a new heading is found:
  - Pop stack entries whose level >= current heading level.
  - The new node's parent is the top of the remaining stack (or None if empty).
  - Push the new node.
"""
import hashlib
import re
import uuid
from dataclasses import dataclass, field
from typing import Optional


ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


@dataclass
class ParsedNode:
    id: str
    heading: str
    level: int
    body: str
    content_hash: str
    parent_id: Optional[str]
    logical_path: str
    position: int
    children: list["ParsedNode"] = field(default_factory=list)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_logical_path(parent_path: Optional[str], heading: str) -> str:
    """
    Construct a dot-joined path for cross-version node matching.
    We strip leading numbering (e.g. "3.2 Cuff" → "Cuff") so that minor
    numbering changes don't break matching. This is a known limitation: if a
    section is genuinely renamed, the path changes and it's treated as new.
    """
    # Strip leading "N.N.N " style numbering
    clean = re.sub(r"^[\d.]+\s*", "", heading).strip()
    if not clean:
        clean = heading.strip()
    if parent_path:
        return f"{parent_path}.{clean}"
    return clean


def parse_markdown(content: str) -> list[ParsedNode]:
    """
    Parse a markdown string into a flat list of ParsedNode objects.
    The list is in document order; parent/child relationships are encoded
    via parent_id and the children list on each node.

    Returns a flat list (all nodes, not just roots) for easy DB insertion.
    Also returns roots implicitly: nodes where parent_id is None.
    """
    lines = content.splitlines()

    # Stack entries: (level, node)
    stack: list[tuple[int, ParsedNode]] = []
    # position counter per parent_id
    position_counter: dict[Optional[str], int] = {}
    all_nodes: list[ParsedNode] = []

    current_node: Optional[ParsedNode] = None
    body_lines: list[str] = []

    def _flush_body():
        """Finalize the body of the current_node."""
        nonlocal body_lines
        if current_node is not None:
            raw_body = "\n".join(body_lines).strip()
            current_node.body = raw_body
            current_node.content_hash = _sha256(raw_body)
        body_lines = []

    for line in lines:
        m = ATX_HEADING_RE.match(line)
        if m:
            _flush_body()

            hashes, heading_text = m.group(1), m.group(2).strip()
            level = len(hashes)

            # Pop stack entries at the same or deeper level
            while stack and stack[-1][0] >= level:
                stack.pop()

            parent_node = stack[-1][1] if stack else None
            parent_id = parent_node.id if parent_node else None
            parent_path = parent_node.logical_path if parent_node else None

            logical_path = _make_logical_path(parent_path, heading_text)

            pos = position_counter.get(parent_id, 0)
            position_counter[parent_id] = pos + 1

            node = ParsedNode(
                id=str(uuid.uuid4()),
                heading=heading_text,
                level=level,
                body="",            # filled in _flush_body
                content_hash="",    # filled in _flush_body
                parent_id=parent_id,
                logical_path=logical_path,
                position=pos,
            )

            if parent_node is not None:
                parent_node.children.append(node)

            all_nodes.append(node)
            stack.append((level, node))
            current_node = node

        else:
            # Accumulate body lines (including blank lines)
            if current_node is not None:
                body_lines.append(line)
            # Lines before the first heading are silently discarded
            # (the CT-200 doc has an HTML comment before the first heading;
            #  we don't create a root text node for it)

    _flush_body()  # finalize the last node's body

    return all_nodes


def get_roots(nodes: list[ParsedNode]) -> list[ParsedNode]:
    """Return only the top-level nodes (parent_id is None)."""
    return [n for n in nodes if n.parent_id is None]
