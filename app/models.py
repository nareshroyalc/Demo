"""Chat models the agent can answer with: Groq models (listed live from the Groq API) plus the configured Gemini model.

GET /api/models returns list_models(); /agent and /agent/stream validate an optional `model` id with resolve().
"""
from __future__ import annotations

import os
import re
import threading
import time

import httpx

from . import config

GROQ_URL = "https://api.groq.com/openai/v1/models"
CACHE_TTL = 600  # seconds (10 min)
# Not chat models with function calling: speech, transcription, safety classifiers, embeddings.
_EXCLUDE = re.compile(r"whisper|tts|guard|safeguard|embed|orpheus|playai|distil|compound", re.I)
# Preferred default Groq models (first one that is live wins); GROQ_CHAT_MODEL overrides.
_PREFERRED = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "openai/gpt-oss-20b"]

_cache: dict = {"at": 0.0, "groq": []}
_lock = threading.Lock()


def groq_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _groq_models() -> list[dict]:
    if not groq_key():
        return []
    with _lock:
        if _cache["groq"] and time.monotonic() - _cache["at"] < CACHE_TTL:
            return _cache["groq"]
        try:
            r = httpx.get(GROQ_URL, headers={"Authorization": f"Bearer {groq_key()}"}, timeout=15)
            r.raise_for_status()
            out = []
            for m in r.json().get("data", []):
                mid, feats = m.get("id", ""), m.get("supported_features")
                if not mid or m.get("active") is False or _EXCLUDE.search(mid):
                    continue
                if isinstance(feats, list) and "tools" not in feats:  # Groq lists tool support per model
                    continue
                if "text" not in (m.get("output_modalities") or ["text"]):
                    continue
                out.append({"id": mid, "provider": "groq", "label": m.get("name") or mid})
            out.sort(key=lambda x: (_PREFERRED.index(x["id"]) if x["id"] in _PREFERRED else len(_PREFERRED), x["id"]))
            _cache.update(at=time.monotonic(), groq=out)
        except Exception as e:  # keep serving the last good list (or Gemini only)
            print(f"models: Groq model list unavailable ({type(e).__name__})", flush=True)
            _cache["at"] = time.monotonic() - CACHE_TTL + 60  # retry in a minute
        return _cache["groq"]


def gemini_model() -> dict:
    return {"id": config.CHAT_MODEL, "provider": "gemini", "label": f"Gemini {config.CHAT_MODEL.removeprefix('gemini-')}"}


def list_models() -> list[dict]:
    return [*_groq_models(), gemini_model()]


def default_model() -> dict:
    groq = _groq_models()
    if groq:
        want = os.getenv("GROQ_CHAT_MODEL", "").strip()
        return next((m for m in groq if m["id"] == want), groq[0])
    return gemini_model()


def resolve(model_id: str | None) -> dict:
    """The model dict for an id (None = default). Raises KeyError for ids not in list_models()."""
    if not model_id:
        return default_model()
    for m in list_models():
        if m["id"] == model_id:
            return m
    raise KeyError(model_id)
