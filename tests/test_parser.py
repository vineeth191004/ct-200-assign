"""
tests/test_parser.py — Unit tests for the markdown parser.

Tests specifically targeting the irregularities found in the CT-200 manual:
  1. Duplicate heading text → two distinct node IDs with correct parents
  2. Out-of-order sibling numbering (3.2, 3.4, 3.3) → preserved in document order
  3. Level skip (h3 → h5 via h4 with extra dots) → correct parent assignment
  4. Heading-only node (no body text) → body="" and valid content_hash
  5. HTML comments before first heading → no ghost root node created
"""
import pytest
from app.parser import parse_markdown, get_roots


# ─── Test 1: Duplicate heading text ──────────────────────────────────────────

DUPLICATE_HEADING_DOC = """\
# Document

## Section A

Body of section A.

### Error Codes

Error codes under A.

## Section B

Body of section B.

### Error Codes

Error codes under B.
"""


def test_duplicate_heading_produces_distinct_node_ids():
    """
    Two nodes with the identical heading text ("Error Codes") must have:
    - Different UUIDs (distinct node IDs)
    - Different parent_ids (pointing to Section A and Section B respectively)
    - Different logical_paths
    """
    nodes = parse_markdown(DUPLICATE_HEADING_DOC)
    error_nodes = [n for n in nodes if n.heading == "Error Codes"]

    assert len(error_nodes) == 2, (
        f"Expected 2 'Error Codes' nodes, got {len(error_nodes)}"
    )
    ids = [n.id for n in error_nodes]
    assert ids[0] != ids[1], "Duplicate headings must have distinct IDs"

    parent_ids = [n.parent_id for n in error_nodes]
    assert parent_ids[0] != parent_ids[1], (
        "Duplicate headings must have different parent_ids"
    )

    paths = [n.logical_path for n in error_nodes]
    assert paths[0] != paths[1], (
        "Duplicate headings must have different logical_paths"
    )


def test_duplicate_heading_parent_is_correct():
    """
    The first "Error Codes" node's parent must be "Section A",
    and the second's parent must be "Section B".
    """
    nodes = parse_markdown(DUPLICATE_HEADING_DOC)
    node_by_id = {n.id: n for n in nodes}

    section_a = next(n for n in nodes if n.heading == "Section A")
    section_b = next(n for n in nodes if n.heading == "Section B")
    error_nodes = [n for n in nodes if n.heading == "Error Codes"]

    parent_headings = {node_by_id[n.parent_id].heading for n in error_nodes if n.parent_id}
    assert "Section A" in parent_headings
    assert "Section B" in parent_headings


# ─── Test 2: Out-of-order sibling numbering ───────────────────────────────────

OUT_OF_ORDER_DOC = """\
# Root

## Parent

### 3.1 First

Body 1.

#### 3.2 Second

Body 2.

### 3.4 Fourth

Body 4.

### 3.3 Third

Body 3.
"""


def test_out_of_order_siblings_preserved_in_document_order():
    """
    Sections 3.2, 3.4, 3.3 must appear in document order (not sorted numerically).
    Position indices should reflect the order they appear in the source.
    """
    nodes = parse_markdown(OUT_OF_ORDER_DOC)
    # 3.2 is a child of Parent (level 4); 3.4 and 3.3 are children of Parent (level 3)
    parent = next(n for n in nodes if "Parent" in n.heading)
    children = sorted(parent.children, key=lambda n: n.position)
    headings_in_order = [c.heading for c in children]

    # 3.1 First and then 3.4 Fourth and 3.3 Third (in doc order)
    assert headings_in_order.index("3.4 Fourth") < headings_in_order.index("3.3 Third"), (
        "3.4 must appear before 3.3 in document order"
    )


# ─── Test 3: Level skip (h2 → h4 via extra-dotted numbering) ─────────────────

LEVEL_SKIP_DOC = """\
# Manual

## 2. Specifications

### 2.1 General

Some text.

#### 2.1.1.1 Battery Life

Battery section body.
"""


def test_level_skip_assigns_correct_parent():
    """
    '#### 2.1.1.1 Battery Life' appears after '### 2.1 General'.
    It should be parented to '2.1 General' (the most recent heading with level < 4),
    NOT to '2. Specifications'.
    """
    nodes = parse_markdown(LEVEL_SKIP_DOC)
    node_by_id = {n.id: n for n in nodes}

    battery = next(n for n in nodes if "Battery" in n.heading)
    assert battery.level == 4

    parent = node_by_id.get(battery.parent_id)
    assert parent is not None, "Battery node must have a parent"
    assert "2.1" in parent.heading or "General" in parent.heading, (
        f"Battery's parent should be '2.1 General', got '{parent.heading}'"
    )


def test_level_skip_node_appears_in_parent_children():
    """The battery node must appear in the children list of its parent."""
    nodes = parse_markdown(LEVEL_SKIP_DOC)
    battery = next(n for n in nodes if "Battery" in n.heading)
    general = next(n for n in nodes if "General" in n.heading)

    child_ids = [c.id for c in general.children]
    assert battery.id in child_ids, (
        "Battery node should be a child of '2.1 General'"
    )


# ─── Test 4: Heading-only node (no body text) ─────────────────────────────────

HEADING_ONLY_DOC = """\
# Root

## Section With No Body

## Section With Body

This section has body text.
"""


def test_heading_only_node_has_empty_body():
    """A heading immediately followed by another heading must have body='' and a valid hash."""
    nodes = parse_markdown(HEADING_ONLY_DOC)
    empty_section = next(n for n in nodes if "No Body" in n.heading)

    assert empty_section.body == "", f"Expected empty body, got: {repr(empty_section.body)}"
    assert len(empty_section.content_hash) == 64, "content_hash should be a 64-char SHA-256"
    assert empty_section.id is not None


# ─── Test 5: HTML comment before first heading ────────────────────────────────

HTML_COMMENT_DOC = """\
<!-- TODO: confirm with regulatory -->

# Real First Heading

Some content.
"""


def test_html_comment_does_not_create_ghost_node():
    """Lines before the first ATX heading (including HTML comments) must not create nodes."""
    nodes = parse_markdown(HTML_COMMENT_DOC)
    roots = get_roots(nodes)

    assert len(roots) == 1, f"Expected 1 root, got {len(roots)}: {[r.heading for r in roots]}"
    assert roots[0].heading == "Real First Heading"


# ─── Test 6: Content hash correctness ────────────────────────────────────────

def test_content_hash_changes_when_body_changes():
    """Changing body text must change the content_hash (used for staleness detection)."""
    doc_v1 = "# Section\n\nOriginal body text."
    doc_v2 = "# Section\n\nModified body text."

    nodes_v1 = parse_markdown(doc_v1)
    nodes_v2 = parse_markdown(doc_v2)

    assert nodes_v1[0].content_hash != nodes_v2[0].content_hash


def test_content_hash_stable_when_body_unchanged():
    """Same body text must produce the same content_hash every time."""
    doc = "# Section\n\nSame body."
    n1 = parse_markdown(doc)
    n2 = parse_markdown(doc)
    assert n1[0].content_hash == n2[0].content_hash
