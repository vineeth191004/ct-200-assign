#!/usr/bin/env bash
# demo.sh — End-to-end demonstration of the CT-200 QA API
# 
# Demonstrates: ingest v1 → browse → create selection → generate test cases
#               → ingest v2 → retrieve generation (shows staleness)
#
# Usage: bash demo.sh
# Requires: server running at localhost:8000 (uvicorn app.main:app)

set -e
BASE="http://localhost:8000"
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

step() { echo -e "\n${BLUE}════════════════════════════════════════${NC}"; echo -e "${YELLOW}STEP $1: $2${NC}"; }
ok()   { echo -e "${GREEN}✓ $1${NC}"; }

# ── Step 1: Ingest v1 ─────────────────────────────────────────────────────────
step 1 "Ingest CT-200 Manual v1"
V1_RESPONSE=$(curl -s -X POST "$BASE/api/v1/documents/ingest" \
  -H "Content-Type: application/json" \
  -d "{\"document_name\": \"CT-200 Manual\", \"source_filename\": \"ct200_manual.md\", \"content\": $(jq -Rs '.' < data/ct200_manual.md)}")

echo "$V1_RESPONSE" | python3 -m json.tool
DOC_ID=$(echo "$V1_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['document']['id'])")
ok "Document ID: $DOC_ID"

# ── Step 2: List top-level sections ──────────────────────────────────────────
step 2 "List top-level sections (v1)"
NODES_RESPONSE=$(curl -s "$BASE/api/v1/documents/$DOC_ID/nodes")
echo "$NODES_RESPONSE" | python3 -m json.tool

# Grab the first node ID (for selection)
FIRST_NODE=$(echo "$NODES_RESPONSE" | python3 -c "import sys,json; nodes=json.load(sys.stdin); print(nodes[0]['id'])")
FOURTH_NODE=$(echo "$NODES_RESPONSE" | python3 -c "import sys,json; nodes=json.load(sys.stdin); print(nodes[3]['id'] if len(nodes)>3 else nodes[0]['id'])")
ok "Nodes retrieved. Using node IDs: $FIRST_NODE, $FOURTH_NODE"

# ── Step 3: Search ────────────────────────────────────────────────────────────
step 3 "Search nodes for 'overpressure'"
curl -s "$BASE/api/v1/documents/nodes/search?q=overpressure" | python3 -m json.tool

# ── Step 4: Get node detail ───────────────────────────────────────────────────
step 4 "Get detail of first node"
curl -s "$BASE/api/v1/documents/nodes/$FIRST_NODE" | python3 -m json.tool

# ── Step 5: Create a selection ────────────────────────────────────────────────
step 5 "Create a version-pinned selection"
SEL_RESPONSE=$(curl -s -X POST "$BASE/api/v1/selections/" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Alarms and Safety Demo\", \"node_ids\": [\"$FOURTH_NODE\"]}")
echo "$SEL_RESPONSE" | python3 -m json.tool
SEL_ID=$(echo "$SEL_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")
ok "Selection ID: $SEL_ID"

# ── Step 6: Generate QA test cases ───────────────────────────────────────────
step 6 "Generate QA test cases via LLM"
GEN_RESPONSE=$(curl -s -X POST "$BASE/api/v1/generations/" \
  -H "Content-Type: application/json" \
  -d "{\"selection_id\": \"$SEL_ID\", \"force_regenerate\": false}")
echo "$GEN_RESPONSE" | python3 -m json.tool
GEN_ID=$(echo "$GEN_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['generation_id'])")
ok "Generation ID: $GEN_ID"

# ── Step 7: Ingest v2 (modified document) ────────────────────────────────────
step 7 "Ingest CT-200 Manual v2 (modified — triggers staleness)"
V2_RESPONSE=$(curl -s -X POST "$BASE/api/v1/documents/ingest" \
  -H "Content-Type: application/json" \
  -d "{\"document_name\": \"CT-200 Manual\", \"source_filename\": \"ct200_manual_v2.md\", \"content\": $(jq -Rs '.' < data/ct200_manual_v2.md)}")
echo "$V2_RESPONSE" | python3 -m json.tool
ok "v2 ingested"

# ── Step 8: Retrieve generation — staleness now visible ───────────────────────
step 8 "Retrieve generation — staleness check (after v2 ingest)"
echo ""
echo "Fetching generation $GEN_ID..."
curl -s "$BASE/api/v1/generations/$GEN_ID" | python3 -m json.tool

echo ""
echo -e "${GREEN}════════════════════════════════════════${NC}"
echo -e "${GREEN}Demo complete! Check the 'staleness' field in step 8 output.${NC}"
echo -e "${GREEN}Nodes whose text changed in v2 will show status: 'stale'${NC}"
echo -e "${GREEN}════════════════════════════════════════${NC}"

# ── Step 9: Diff a node across versions ──────────────────────────────────────
step 9 "Diff a node across v1 and v2"
curl -s "$BASE/api/v1/documents/nodes/$FIRST_NODE/diff" | python3 -m json.tool
