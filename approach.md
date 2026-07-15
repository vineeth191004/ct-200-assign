# Approach Document — CT-200 QA Test Case Generator

## 1. Data Model

### Relational store (SQLite via SQLAlchemy)

| Table | Purpose |
|---|---|
| `documents` | One row per logical document (e.g. "CT-200 Manual") |
| `document_versions` | One row per ingested version; version_number auto-increments |
| `nodes` | One row per heading/section in a specific version's tree |
| `selections` | A named, version-pinned set of node references |
| `selection_nodes` | Join table: Selection ↔ Node (pinned to specific version row) |

### NoSQL store (TinyDB)

Stores LLM-generated output as JSON documents, keyed by `generation_id`. Each record includes:
- The exact `node_snapshots` (node_id + content_hash + body) it was generated from
- The test cases in structured form
- The prompt used
- A `selection_fingerprint` for deduplication

**Why TinyDB over MongoDB:** TinyDB is a pure-Python, file-based JSON store. It fulfills the NoSQL requirement with zero external dependencies or network setup, making the project fully self-contained for evaluation. Migrating to MongoDB would be a 10-line change.

---

## 2. Tree Parsing Decisions

### Parser design
Line-by-line ATX heading parser. Not a generic markdown parser — purpose-built for the CT-200 document and hardened against its specific irregularities.

### Irregularities found in the CT-200 document (and how I found each):

**Irregularity 1 — Level skip (§2.1 → §2.1.1.1)**
Found by: reading the document before writing any code. Section `#### 2.1.1.1 Battery Life Under Typical Use` appears directly under `### 2.1 General Specifications` with no `####` level 4 heading in between — it jumps from h3 to h4 using extra dots in the number.
Fix: stack-based parent resolution. A new heading's parent is the most-recent heading with strictly lower level, regardless of whether intermediate levels exist.

**Irregularity 2 — Out-of-order sibling numbering (3.2 before 3.4 before 3.3)**
Found by: manual scan of heading numbers in §3. Sections appear as 3.1 → 3.2 (as h4) → 3.4 → 3.3.
Fix: we preserve document order entirely; position index is assigned by appearance order, not number. We do NOT sort by section number.

**Irregularity 3 — Duplicate heading text ("Error Codes" in §4 and §7)**
Found by: grepping for duplicate headings after first parsing attempt produced a tree that looked clean but collapsed both under the same logical_path.
Fix: logical_path includes the full ancestor chain. "Alarms and Safety Behavior.Error Codes" ≠ "Troubleshooting.Error Codes". Each node gets a UUID regardless of heading text. Unit tests assert the two nodes have distinct IDs and different parent_ids.

**Irregularity 4 — HTML comment before first heading**
Found by: first parse attempt; the comment line `<!-- TODO: confirm with regulatory -->` appeared before the h1. My first version created a ghost root node for it.
Fix: lines before the first ATX heading are silently discarded. HTML comment lines don't match the `^#{1,6}\s` regex and are accumulated into body_lines, but since no node exists yet, they are dropped.

**Irregularity 5 — Heading-only nodes (no body text)**
The `## 8. Regulatory Information` → `### 8.1 Classification` sequence has the parent heading immediately followed by a child heading with no body text between them.
Fix: body defaults to `""` and content_hash is SHA-256 of `""`. These nodes are valid and tracked for staleness.

---

## 3. Version-Matching Strategy

**Strategy: path-based matching via `logical_path`**

Each node has a `logical_path` = dot-joined chain of (de-numbered) heading titles from root. Example: `"Device Overview.Intended Use"`.

De-numbering: we strip leading `N.N.N` patterns so `"3.2 Cuff Inflation Sequence"` → `"Cuff Inflation Sequence"`. This makes matching robust to minor section renumbering.

**Why path-based:**
- Hash-based alone can't distinguish "same node, changed body" from "different node" — you'd lose staleness granularity.
- Fuzzy title matching (edit distance) adds false positives when sections are genuinely renamed, and is harder to reason about.
- Path-based is explicit, auditable, and fast.

**Known failure modes:**
1. **Genuine section rename**: If `"Device Overview"` is renamed `"Product Overview"`, path-based treats it as deleted + new. Old generations show `node_deleted` staleness, not `stale`. A fuzzy matcher could catch this but risks false positives.
2. **Same-level duplicate headings (same title, same parent)**: Only the first match is used; the second is treated as a new node. This is the known limitation of path-based matching with duplicate headings.
3. **Numbering-only changes at the path level**: De-numbering mitigates this, but a section titled purely by number (e.g. `"1"`) would still match if the number is stable.

---

## 4. LLM Prompt Design + Structured Output Strategy

### Prompt design
- System prompt: role-sets the LLM as a QA engineer for medical devices; instructs JSON-only output with no markdown or prose.
- User prompt: reconstructed text of selected nodes; includes the schema inline.
- Temperature: 0.3 (low, for consistent structured output).
- Max tokens: 2048.

### Structured output validation
Response is validated against the `TestCaseResponse` Pydantic model (`test_cases: list[TestCase]`). Each `TestCase` requires: id, title, steps (list), expected_result, section_reference, priority.

### Retry strategy (3 attempts):
- Attempt 1: plain prompt.
- Attempt 2+: prepends `"IMPORTANT: Your previous response was not valid JSON. Respond ONLY with JSON."` to the user prompt.
- Between attempts: try to extract a JSON object from the raw response even if it has surrounding prose (regex `{.*}` extraction).
- All fail: store `status="error"`, `test_cases=[]`, `error_message=<last raw response[:500]>`. The API returns this honestly — the consumer sees the error and can retry.

### Duplicate submission policy: **Idempotent by selection fingerprint**
The fingerprint is SHA-256 of the sorted list of node IDs. If the exact same node set is submitted again, the existing generation is returned without an LLM call. `force_regenerate=True` bypasses this with a random fingerprint. Rationale: re-submitting the same selection is almost always an accidental retry; paying for another LLM call would be wasteful and produce a near-identical result.

---

## 5. Staleness / Impact Detection

At retrieval time, for each node snapshot in a generation:
1. Look up the current latest version's node with the same `logical_path`.
2. Compare stored `content_hash` vs current `content_hash`.
3. Return per-node status: `fresh` | `stale` | `node_deleted`.

**Honest limits of this approach:**
- Detection is binary: a one-word wording change triggers `stale` identically to a changed safety-critical pressure threshold (e.g., 40 mmHg → 30 mmHg in §3.2). The system cannot tell you *how important* the change is without another LLM call.
- `node_deleted` is triggered when the logical_path disappears in the new version (section renamed or removed). It's a conservative flag.
- A node can show `fresh` even if its *children* changed — staleness is node-level, not subtree-level.

---

## 6. Decision Log

**Q1: What's the one part of this system most likely to silently give wrong results without erroring?**

The `logical_path` matching in versioning. If two sections have the same de-numbered title chain (e.g. two siblings both called "Error Codes"), the second one silently gets matched to the wrong node in the next version — the staleness check will compare the wrong body text and return `fresh` when it should be `stale`. To catch this: unit tests assert that duplicate headings produce distinct logical_paths (they do, because the ancestor chain differs), and I would add a uniqueness constraint on `(version_id, logical_path)` in production.

**Q2: Where did you choose simplicity over correctness, and what would break first in production?**

TinyDB over MongoDB. TinyDB has no indexing — `find_by_node_id` does a full table scan that searches inside every record's `node_snapshots` array. With thousands of generations this becomes O(n) slow. In production, MongoDB with an array field index on `node_snapshots.node_id` would be the fix.

Also: the de-numbering in `_make_logical_path` is a simple regex strip. It would fail on headings like `"1. Overview (Draft)"` where the numbering removal leaves `"Overview (Draft)"` — fine, but a heading like `"1."` alone would de-number to an empty string, falling back to the raw heading. Edge case documented but not handled.

**Q3: Name one input your system does not handle, and what happens when it sees it.**

A markdown document where headings are expressed as setext style (`Overview\n=========` instead of `# Overview`). The parser's `ATX_HEADING_RE` only matches `#`-prefixed lines. If the document used setext headings, the entire content would be treated as body text of the document root with zero nodes created — the ingestion would succeed (no error) but return an empty tree. The API would return an empty list for `/nodes`, silently wrong. Fix: add setext detection in the line-by-line loop.

---

## 7. What I'd do differently with more time

1. Add a `(version_id, logical_path)` unique constraint to catch path collisions at the DB level.
2. Replace TinyDB with MongoDB Atlas + array indexing for scalable node-based queries.
3. Add a semantic diff option: when a node is flagged `stale`, call the LLM with the old and new body to produce a human-readable change summary (e.g. "pressure threshold changed from 40 to 30 mmHg").
4. Add subtree-level staleness: if any descendant of a selected node changed, flag the parent generation as potentially affected.
5. Add a webhook or background job that notifies selections when their pinned nodes go stale after a new ingestion.
