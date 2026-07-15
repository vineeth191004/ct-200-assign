"""
app/llm.py — LLM client with structured output, retry logic, and error handling.

Supports two providers (configured via LLM_PROVIDER env var):
  - "gemini": Google Generative AI (google-generativeai SDK) — for AQ. keys
  - "groq":   Groq API — for gsk_ keys

Prompt design
-------------
We send the full reconstructed text of the selected nodes along with a
structured-output prompt requesting 3–5 QA test cases in a JSON schema.

The response is validated against the TestCaseResponse Pydantic schema.
If validation fails (malformed JSON, wrong keys, missing fields), we retry
up to MAX_RETRIES times. If all retries fail, we store the raw last response
text as a "partial" generation rather than crashing the API.

Duplicate submission policy: IDEMPOTENT BY SELECTION FINGERPRINT
----------------------------------------------------------------
The selection fingerprint is the SHA-256 of the sorted list of node IDs.
If the exact same set of nodes is submitted again, we return the *existing*
generation instead of calling the LLM again. Pass force_regenerate=True
to bypass this and always call the LLM.
"""
import hashlib
import json
import re
import uuid
from typing import Optional

from pydantic import BaseModel, ValidationError

from app.config import settings

MAX_RETRIES = 3


# ── Pydantic schema for structured LLM output ─────────────────────────────────

class TestCase(BaseModel):
    id: str
    title: str
    steps: list[str]
    expected_result: str
    section_reference: str
    priority: str  # "high" | "medium" | "low"


class TestCaseResponse(BaseModel):
    test_cases: list[TestCase]


# ── Prompt ────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a QA engineer specializing in medical device software validation.
Your task is to generate detailed, traceable QA test cases for a given section of a medical device technical manual.
Each test case must be concrete and specific — not generic. Include boundary values and safety-critical checks where relevant.

IMPORTANT: You must respond with ONLY a valid JSON object. No markdown, no code fences, no commentary.
The JSON must match this exact schema:
{
  "test_cases": [
    {
      "id": "TC-001",
      "title": "short descriptive title",
      "steps": ["Step 1: ...", "Step 2: ..."],
      "expected_result": "clear, measurable expected outcome",
      "section_reference": "section heading this test traces to",
      "priority": "high"
    }
  ]
}
Generate between 3 and 5 test cases. Respond with JSON only — no other text."""


def _build_user_prompt(sections_text: str, retry_count: int = 0) -> str:
    prefix = ""
    if retry_count > 0:
        prefix = (
            "IMPORTANT: Your previous response was not valid JSON. "
            "Respond ONLY with a JSON object matching the schema. No other text.\n\n"
        )
    return (
        f"{prefix}Generate QA test cases for the following document section(s):\n\n"
        f"---\n{sections_text}\n---\n\n"
        "Respond with the JSON object only."
    )


def _extract_json(text: str) -> str:
    text = text.strip()
    # Strip markdown code fences if present
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"```\s*$", "", text, flags=re.MULTILINE)
    text = text.strip()
    if text.startswith("{"):
        return text
    # Find first { ... } block
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return match.group(0)
    return text


# ── Provider: Gemini ──────────────────────────────────────────────────────────

_gemini_client = None


def _call_gemini(user_prompt: str) -> str:
    from google import genai
    from google.genai import types
    global _gemini_client
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set in .env")
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=api_key)

    full_prompt = f"{SYSTEM_PROMPT}\n\n{user_prompt}"
    response = _gemini_client.models.generate_content(
        model=settings.LLM_MODEL,
        contents=full_prompt,
    )
    return response.text or ""


# ── Provider: Groq ────────────────────────────────────────────────────────────

_groq_client = None


def _call_groq(user_prompt: str) -> str:
    global _groq_client
    from groq import Groq
    if _groq_client is None:
        if not settings.GROQ_API_KEY:
            raise RuntimeError("GROQ_API_KEY is not set in .env")
        _groq_client = Groq(api_key=settings.GROQ_API_KEY)
    response = _groq_client.chat.completions.create(
        model=settings.LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.3,
        max_tokens=2048,
    )
    return response.choices[0].message.content or ""


def _call_llm(user_prompt: str) -> str:
    """Dispatch to the configured LLM provider."""
    provider = settings.LLM_PROVIDER.lower()
    if provider == "gemini":
        return _call_gemini(user_prompt)
    elif provider == "groq":
        return _call_groq(user_prompt)
    else:
        raise RuntimeError(f"Unknown LLM_PROVIDER: {provider!r}. Use 'gemini' or 'groq'.")


# ── Main generation function ──────────────────────────────────────────────────

def generate_test_cases(
    node_snapshots: list[dict],
    selection_id: str,
    document_id: str,
    selection_fingerprint: str,
) -> dict:
    """
    Build context from node_snapshots, call the LLM, validate output,
    and return a generation record ready to be stored in TinyDB.
    """
    from app import nosql  # lazy import to avoid circular

    # ── Deduplication check ───────────────────────────────────────────────────
    existing = nosql.find_by_fingerprint(selection_fingerprint)
    if existing:
        return {"deduplicated": True, "record": existing}

    # ── Reconstruct text ──────────────────────────────────────────────────────
    sections_text = "\n\n".join(
        f"## {snap['heading']}\n{snap['body']}"
        for snap in node_snapshots
        if snap.get("body", "").strip()
    )
    if not sections_text.strip():
        sections_text = "\n\n".join(
            f"## {snap['heading']}" for snap in node_snapshots
        )

    # ── LLM call with retry ───────────────────────────────────────────────────
    last_raw = ""
    parsed: Optional[TestCaseResponse] = None

    for attempt in range(MAX_RETRIES):
        user_prompt = _build_user_prompt(sections_text, retry_count=attempt)
        try:
            last_raw = _call_llm(user_prompt)
            json_str = _extract_json(last_raw)
            data = json.loads(json_str)
            parsed = TestCaseResponse.model_validate(data)
            break  # success
        except (json.JSONDecodeError, ValidationError, Exception) as e:
            last_raw = last_raw or str(e)
            continue

    # ── Build the record ──────────────────────────────────────────────────────
    if parsed is not None:
        test_cases = [tc.model_dump() for tc in parsed.test_cases]
        status = "success"
        error_message = None
    else:
        test_cases = []
        status = "error"
        error_message = (
            f"LLM returned malformed output after {MAX_RETRIES} attempts. "
            f"Last raw response (truncated): {last_raw[:500]}"
        )

    record = {
        "generation_id": str(uuid.uuid4()),
        "selection_id": selection_id,
        "document_id": document_id,
        "selection_fingerprint": selection_fingerprint,
        "node_snapshots": node_snapshots,
        "test_cases": test_cases,
        "prompt_used": SYSTEM_PROMPT,
        "llm_model": settings.LLM_MODEL,
        "status": status,
        "error_message": error_message,
    }

    stored = nosql.insert_generation(record)
    return {"deduplicated": False, "record": stored}


def make_selection_fingerprint(node_ids: list[str]) -> str:
    """SHA-256 of the sorted, joined node IDs — used for deduplication."""
    joined = ",".join(sorted(node_ids))
    return hashlib.sha256(joined.encode()).hexdigest()
