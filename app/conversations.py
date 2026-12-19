"""Chat conversations (threads) per user: the sidebar list, rendered message history, and the turn bookkeeping
/agent and /agent/stream do around each run.

Two stores, one id:
  data/app.db              conversations + messages (what the UI renders: text, steps, sources)
  data/checkpoints.sqlite  LangGraph SqliteSaver, thread_id "{user_id}:{conversation_id}" (what the model remembers)
Every endpoint filters by the caller's user id, so another user's conversation is a 404, never a 403.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import delete, select

from . import auth, db

router = APIRouter(prefix="/api/conversations", tags=["conversations"])
TITLE_WORDS = 6


def _iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()  # SQLite hands back naive UTC


def conv_dict(c: db.Conversation) -> dict:
    return {"id": c.id, "title": c.title or "New chat", "persona": c.persona, "model": c.model,
            "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at)}


def msg_dict(m: db.Message) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "meta": m.meta or {}, "created_at": _iso(m.created_at)}


def auto_title(question: str) -> str:
    """First ~6 words of the first question (no extra LLM call)."""
    words = question.split()
    t = " ".join(words[:TITLE_WORDS])
    return (t[:120] + ("..." if len(words) > TITLE_WORDS or len(t) > 120 else "")) or "New chat"


def thread_id(user_id: str, conversation_id: str) -> str:
    return f"{user_id}:{conversation_id}"


def _owned(s, user_id: str, cid: str) -> db.Conversation:
    c = s.get(db.Conversation, cid)
    if c is None or c.user_id != user_id:
        raise HTTPException(404, "conversation not found")
    return c


# ---- turn bookkeeping (used by app/main.py) ---------------------------------------------------------
def begin_turn(user: dict, cid: str | None, question: str, persona: str, model: str) -> tuple[str, str, list[dict]]:
    """Find (404 if not the caller's) or create the conversation, title it from the first question, store the user
    message. Returns (conversation_id, title, earlier text turns for the plain engine, which has no checkpointer)."""
    with db.session() as s:
        if cid:
            c = _owned(s, user["id"], cid)
        else:
            c = db.Conversation(user_id=user["id"])
            s.add(c)
        if not c.title:
            c.title = auto_title(question)
        c.persona, c.model, c.updated_at = persona, model, db.utcnow()
        s.flush()
        prior = s.scalars(select(db.Message).where(db.Message.conversation_id == c.id).order_by(db.Message.id)).all()
        history = [{"role": m.role, "text": m.content} for m in prior if m.content and not (m.meta or {}).get("error")]
        s.add(db.Message(conversation_id=c.id, role="user", content=question, meta={"persona": persona, "model": model}))
        s.commit()
        return c.id, c.title, history


def finish_turn(cid: str, res: dict, steps: list[dict] | None = None) -> None:
    """Store the assistant message (answer + the trace the UI renders). Best effort: never breaks the reply."""
    meta: dict[str, Any] = {k: res.get(k) for k in ("persona", "model", "provider", "trace_id", "error") if res.get(k)}
    meta["steps"] = steps if steps is not None else (res.get("steps") or [])
    meta["sources"] = res.get("sources") or []
    if res.get("error") and res.get("message"):
        meta["error"] = res["message"]
    try:
        with db.session() as s:
            s.add(db.Message(conversation_id=cid, role="assistant", content=res.get("answer") or "", meta=meta))
            c = s.get(db.Conversation, cid)
            if c is not None:
                c.updated_at = db.utcnow()
            s.commit()
    except Exception as e:  # pragma: no cover
        print(f"conversations: could not store the reply ({type(e).__name__})", flush=True)


def _delete_checkpoint(tid: str) -> None:
    try:
        from . import agent_graph

        agent_graph.delete_thread(tid)
    except Exception as e:  # pragma: no cover  (LangGraph missing: nothing was checkpointed)
        print(f"conversations: checkpoint delete skipped ({type(e).__name__})", flush=True)


# ---- endpoints --------------------------------------------------------------------------------------
class CreateBody(BaseModel):
    title: str | None = None
    persona: str | None = None
    model: str | None = None


class RenameBody(BaseModel):
    title: str


@router.get("")
def list_conversations(user: dict = Depends(auth.current_user)):
    with db.session() as s:
        rows = s.scalars(select(db.Conversation).where(db.Conversation.user_id == user["id"])
                         .order_by(db.Conversation.updated_at.desc()).limit(200)).all()
        return [conv_dict(c) for c in rows]


@router.post("", status_code=201)
def create_conversation(body: CreateBody, user: dict = Depends(auth.current_user)):
    if body.persona and body.persona not in user["personas"]:
        raise HTTPException(403, f"persona '{body.persona}' is not available to your role")
    with db.session() as s:
        c = db.Conversation(user_id=user["id"], title=(body.title or "").strip()[:200], persona=body.persona or "",
                            model=body.model or "")
        s.add(c)
        s.commit()
        return conv_dict(c)


@router.get("/{cid}")
def get_conversation(cid: str, user: dict = Depends(auth.current_user)):
    with db.session() as s:
        c = _owned(s, user["id"], cid)
        msgs = s.scalars(select(db.Message).where(db.Message.conversation_id == cid).order_by(db.Message.id)).all()
        return {**conv_dict(c), "messages": [msg_dict(m) for m in msgs]}


@router.patch("/{cid}")
def rename_conversation(cid: str, body: RenameBody, user: dict = Depends(auth.current_user)):
    title = body.title.strip()[:200]
    if not title:
        raise HTTPException(400, "title is required")
    with db.session() as s:
        c = _owned(s, user["id"], cid)
        c.title = title
        s.commit()
        return conv_dict(c)


@router.delete("/{cid}", status_code=204)
def delete_conversation(cid: str, user: dict = Depends(auth.current_user)):
    with db.session() as s:
        c = _owned(s, user["id"], cid)
        s.execute(delete(db.Message).where(db.Message.conversation_id == cid))
        s.delete(c)
        s.commit()
    _delete_checkpoint(thread_id(user["id"], cid))
    return Response(status_code=204)
