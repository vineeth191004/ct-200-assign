"""
app/main.py — FastAPI application entrypoint.
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import init_db
from app.routers import documents, selections, generations


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(
    title="CT-200 QA Test Case Generator",
    description=(
        "Backend API for the CardioTrack CT-200 medical device manual. "
        "Parses markdown into a versioned hierarchical tree, supports "
        "LLM-powered QA test case generation, and tracks staleness."
    ),
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(documents.router)
app.include_router(selections.router)
app.include_router(generations.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "CT-200 QA Test Case Generator"}
