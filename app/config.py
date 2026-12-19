"""Central configuration. Reads .env once; everything else imports from here."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# DATA_DIR: every writable file (app.db, checkpoints.sqlite, qdrant/, chunks.json, semantic/, mlruns/) lives here.
# Default = the repo's data/ folder (unchanged local behaviour). On Render it is the persistent disk (/var/data);
# on first boot the read-only seed files (demo.db, PDFs, semantic YAML) are copied there from the repo's data/.
SEED_DATA_DIR = ROOT / "data"
_DATA_DIR_ENV = os.getenv("DATA_DIR", "").strip()
DATA_DIR = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else SEED_DATA_DIR
DOCS_DIR = DATA_DIR / "docs"
DB_PATH = DATA_DIR / "demo.db"
QDRANT_PATH = DATA_DIR / "qdrant"
MLRUNS_DIR = (DATA_DIR / "mlruns") if _DATA_DIR_ENV else (ROOT / "mlruns")
SEED_ITEMS = ("demo.db", "chunks.json", "docs", "semantic")  # never app.db / checkpoints / qdrant (runtime state)
SKILLS_DIR = ROOT / "skills"
UI_DIR = ROOT / "ui"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
CHAT_MODEL = os.getenv("GEMINI_CHAT_MODEL", "gemini-3.1-flash-lite")
EMBED_DIM = 768

# /mcp auth: per-user tokens (app/mcp_auth.py). MCP_ALLOW_ANONYMOUS=1 is a LOCAL-DEV-ONLY escape hatch: requests
# without a token then run as MCP_SERVICE_ROLE (default admin). Never set it on a hosted server.
MCP_ALLOW_ANONYMOUS = os.getenv("MCP_ALLOW_ANONYMOUS", "0").strip().lower() in ("1", "true", "yes", "on")
MCP_RATE_PER_MIN = int(os.getenv("MCP_RATE_PER_MIN", "60"))  # per token
APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip()  # HTTP Basic password for UI, /agent and /api (unset = open)
AGENT_ENGINE = os.getenv("AGENT_ENGINE", "langgraph").strip().lower()  # "langgraph" or "plain" (hand-written loop)
PROMPT_CACHE = os.getenv("PROMPT_CACHE", "auto").strip().lower()  # "auto" (try, fall back silently) or "off"
PROMPT_CACHE_TTL_SECONDS = int(os.getenv("PROMPT_CACHE_TTL_SECONDS", "3600"))
AGENT_RATE_PER_MIN = int(os.getenv("AGENT_RATE_PER_MIN", "8"))  # per client IP

# Neo4j (semantic-layer schema graph; optional - an in-memory graph is used when unset/unreachable)
NEO4J_URI = os.getenv("NEO4J_URI", "").strip()
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "").strip()
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "").strip()
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "").strip()

COLLECTION = "brightline_docs"
CHUNK_CHARS = 900
CHUNK_OVERLAP = 150
SQL_MAX_ROWS = 200


def ensure_data_dir() -> list[str]:
    """Copy missing seed files from the repo's data/ into DATA_DIR (no-op when DATA_DIR is data/ itself).
    Never overwrites: files already on the disk (edited YAML, a newer demo.db) win on every later boot."""
    if DATA_DIR == SEED_DATA_DIR.resolve() or DATA_DIR == SEED_DATA_DIR:
        return []
    copied: list[str] = []
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for item in SEED_ITEMS:
        src = SEED_DATA_DIR / item
        files = [src] if src.is_file() else (sorted(f for f in src.rglob("*") if f.is_file()) if src.is_dir() else [])
        for f in files:
            dst = DATA_DIR / f.relative_to(SEED_DATA_DIR)
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
                copied.append(str(f.relative_to(SEED_DATA_DIR)).replace("\\", "/"))
    if copied:
        print(f"data: seeded {len(copied)} file(s) into DATA_DIR={DATA_DIR}", flush=True)
    return copied


try:
    ensure_data_dir()  # before db / retrieval / semantic layer open anything under DATA_DIR
except OSError as e:  # pragma: no cover - surfaced in the logs, the app then fails loudly on first use
    print(f"data: could not prepare DATA_DIR={DATA_DIR} ({e})", flush=True)
