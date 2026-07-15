# CT-200 QA Test Case Generator

A FastAPI backend that turns the CardioTrack CT-200 medical device manual into a browsable, versioned tree and generates QA test cases from sections using an LLM — with staleness tracking as the document changes.

## Setup

### 1. Prerequisites

```bash
python3 --version   # 3.11+ required
pip3 install -r requirements.txt
```

### 2. Environment variables

```bash
cp .env.example .env
# Edit .env and set your GEMINI_API_KEY or GROQ_API_KEY
# If using Gemini, set LLM_PROVIDER=gemini and LLM_MODEL=models/gemini-3.1-flash-lite
# If using Groq, set LLM_PROVIDER=groq and LLM_MODEL=llama-3.3-70b-versatile
```

### 3. Run the server

```bash
uvicorn app.main:app --reload
```

API docs at: http://localhost:8000/docs

---

## Running Tests

```bash
pytest tests/ -v
```

Runs without an LLM key. Tests cover:
- Parser irregularities (duplicate headings, level skips, out-of-order siblings, heading-only nodes, HTML comments)
- Versioning (ingestion, hash matching, diff, staleness)
- API endpoints (ingest, browse, search, diff, selections)

---

## End-to-End Demo (v1 → v2 staleness flow)

```bash
# In one terminal:
uvicorn app.main:app --reload

# In another terminal:
bash demo.sh
```

The demo script:
1. Ingests `ct200_manual.md` as version 1
2. Browses top-level sections
3. Searches for "overpressure"
4. Creates a version-pinned selection
5. Generates QA test cases via LLM
6. **Ingests `ct200_manual_v2.md` as version 2**
7. Retrieves the generation — staleness field shows which nodes changed

---

## API Overview

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/v1/documents/ingest` | Ingest a markdown document (or new version) |
| GET | `/api/v1/documents/` | List all documents |
| GET | `/api/v1/documents/{id}/versions` | List versions |
| GET | `/api/v1/documents/{id}/nodes` | Top-level sections (`?version=1`) |
| GET | `/api/v1/documents/nodes/{id}` | Node detail + children + hash |
| GET | `/api/v1/documents/nodes/search?q=...` | Search headings/body text |
| GET | `/api/v1/documents/nodes/{id}/diff` | Diff node across versions |
| POST | `/api/v1/selections/` | Create version-pinned selection |
| GET | `/api/v1/selections/{id}` | Get selection |
| POST | `/api/v1/generations/` | Generate QA test cases (LLM) |
| GET | `/api/v1/generations/{id}` | Get generation + staleness |
| GET | `/api/v1/generations/by-selection/{id}` | Get by selection |
| GET | `/api/v1/generations/by-node/{id}` | Get by node |

---

## Env Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `LLM_PROVIDER` | `gemini` | The LLM provider to use (`gemini` or `groq`) |
| `GEMINI_API_KEY`| — | **Required** if LLM_PROVIDER=gemini |
| `GROQ_API_KEY` | — | **Required** if LLM_PROVIDER=groq |
| `DATABASE_URL` | `sqlite:///./ct200.db` | SQLite path |
| `TINYDB_PATH` | `./ct200_nosql.json` | TinyDB JSON file path |
| `LLM_MODEL` | `models/gemini-3.1-flash-lite` | Model name to use |

---

## Project Structure

```
app/
├── main.py          # FastAPI app
├── config.py        # Settings
├── database.py      # SQLAlchemy setup
├── models.py        # ORM models
├── schemas.py       # Pydantic schemas
├── parser.py        # Markdown → tree parser
├── versioning.py    # Ingestion + diff + staleness
├── llm.py           # Groq client + retry
├── nosql.py         # TinyDB wrapper
└── routers/
    ├── documents.py   # Browse + diff API
    ├── selections.py  # Selection API
    └── generations.py # Generation + retrieval API
data/
├── ct200_manual.md    # v1 source document
└── ct200_manual_v2.md # v2 with changes
tests/
├── test_parser.py     # Parser unit tests
├── test_versioning.py # Versioning tests
└── test_api.py        # API integration tests
```
