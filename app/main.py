"""FastAPI app: /mcp (retrieval-only MCP), /agent (retrieval + generation), plus small JSON APIs and the UI.

Run:  python -m uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import base64
import contextlib
import json
import logging
import re
import secrets
import time
from collections import defaultdict, deque

import contextvars

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import access_admin, agent, auth, config, conversations, db, embeddings, mcp_auth, guard, ingest, observability, personas, prompt_cache, retrieval, semantic_layer
from . import models as model_registry
from .mcp_server import mcp


def _ensure_index() -> None:
    """Hosted disks (e.g. Render free) are wiped on restart: rebuild the vector index if it is missing."""
    if not embeddings.available():
        return
    try:
        q = retrieval.get_qdrant()
        if q.collection_exists(config.COLLECTION) and q.count(config.COLLECTION).count > 0:
            return
        print("startup: vector index missing, re-indexing PDFs ...", flush=True)
        print("startup:", ingest.ingest(lambda *_: None), flush=True)
    except Exception as e:  # never block startup; keyword search still works
        print(f"startup: indexing failed ({e}); falling back to keyword search", flush=True)


def _init_app_db() -> None:
    """Create/migrate data/app.db (DATA_DIR) and run the idempotent seed at boot instead of on the first request."""
    try:
        db.session().close()
    except Exception as e:  # never block startup; /health stays up and the error is in the logs
        print(f"startup: app DB init failed ({type(e).__name__}: {e})", flush=True)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    if config.MCP_ALLOW_ANONYMOUS:
        print("WARNING: MCP_ALLOW_ANONYMOUS=1: /mcp accepts calls WITHOUT a token (local dev only)", flush=True)
    await asyncio.to_thread(_init_app_db)
    await asyncio.to_thread(_ensure_index)
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Insight Hub", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(auth.admin)
app.include_router(access_admin.router)
app.include_router(access_admin.me_router)
app.include_router(conversations.router)
app.include_router(mcp_auth.me)
app.include_router(mcp_auth.admin)

_hits: dict[str, deque] = defaultdict(deque)


class _RedactToken(logging.Filter):
    """The connector URL carries ?token=...; never let it reach the access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(re.sub(r"(token=)[^&\s]+", r"***", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactToken())


def _client_ip(request: Request) -> str:
    """Real client IP behind a proxy (Render): the first X-Forwarded-For hop, else the socket peer. With uvicorn
    --proxy-headers --forwarded-allow-ips="*" request.client.host is that same first hop."""
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _basic_ok(header: str | None) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        _, _, pw = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:
        return False
    return secrets.compare_digest(pw.encode(), config.APP_PASSWORD.encode())


# ---- access control -------------------------------------------------------------------------
#   /health         open (platform health checks)
#   /mcp            per-user token (Bearer header or ?token=), checked by mcp_auth.McpAuthASGI on the route itself
#   /api/auth/*     open (register/login/refresh); /agent, /agent/stream, /api/admin/*, /api/search, /api/tables* need a JWT
#   /agent          additionally rate-limited per client IP (protects the Gemini quota)
@app.middleware("http")
async def access_control(request: Request, call_next):
    path = request.url.path
    if path == "/health":
        return await call_next(request)
    if path.startswith("/mcp"):  # auth + per-user principal + rate limit: mcp_auth.McpAuthASGI wraps the route
        return await call_next(request)
    # Everything else: JWT (Authorization: Bearer) is enforced per route via Depends(auth.current_user);
    # the site-wide HTTP Basic password was replaced by per-user accounts (see app/auth.py).
    if path in ("/agent", "/agent/stream") and request.method == "POST":
        now, window = time.monotonic(), _hits[_client_ip(request)]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= config.AGENT_RATE_PER_MIN:
            msg = "Rate limit reached: please wait a minute and try again."
            if path == "/agent/stream":  # a JSON body on a 200 stream parsed as nothing: the UI showed a blank reply
                return JSONResponse({"detail": msg, "error": "rate_limited"}, status_code=429)
            return JSONResponse({"answer": msg, "steps": [], "sources": [], "error": "rate_limited"})
        window.append(now)
    return await call_next(request)


# ---- agent ---------------------------------------------------------------------------------
class AskBody(BaseModel):
    question: str
    history: list[dict] = []
    thread_id: str | None = None  # legacy alias of conversation_id
    conversation_id: str | None = None  # from /api/conversations; omitted = start a new conversation
    persona: str | None = None  # persona id from /api/personas (default: generalist)
    model: str | None = None  # model id from /api/models (default: a Groq model when GROQ_API_KEY is set, else Gemini)


_engine = {"name": None, "run": None, "stream": None}


def _get_runner():
    """LangGraph by default (AGENT_ENGINE=plain forces the hand-written loop). Falls back to plain if LangGraph
    cannot be imported, so retrieval and /mcp never depend on it."""
    if _engine["run"] is None:
        if config.AGENT_ENGINE == "langgraph":
            try:
                from . import agent_graph

                _engine.update(name="langgraph", run=agent_graph.run_agent, stream=agent_graph.stream_agent)
            except Exception as e:
                print(f"agent: LangGraph unavailable ({e}); using the plain engine", flush=True)
        if _engine["run"] is None:
            _engine.update(name="plain", run=agent.run_agent, stream=agent.stream_agent)
    return _engine["run"]


def _check_persona(body: AskBody, user: dict) -> str:
    """A user may pick only personas their roles grant (role_personas rows); persona tool scope still applies."""
    pid = body.persona or ("generalist" if "generalist" in user["personas"] else (user["personas"] or ["generalist"])[0])
    try:
        personas.get_persona(pid)
    except KeyError:
        raise HTTPException(400, f"unknown persona '{pid}'")
    if pid not in user["personas"]:
        raise HTTPException(403, f"persona '{pid}' is not available to your role")
    return pid


def _check_model(body: AskBody) -> dict:
    """Only models listed by /api/models; Groq needs the LangGraph engine (the plain loop is Gemini-only)."""
    try:
        m = model_registry.resolve(body.model)
    except KeyError:
        raise HTTPException(400, f"unknown model '{body.model}'")
    _get_runner()
    if _engine["name"] != "langgraph" and m["provider"] != "gemini":
        raise HTTPException(400, "Groq models need the LangGraph engine (AGENT_ENGINE=langgraph)")
    return m


def _principal_ctx(user: dict) -> contextvars.Context:
    ctx = contextvars.copy_context()
    ctx.run(guard.current_principal.set, guard.Principal(user["id"], user["roles"], user["attributes"]))
    return ctx


@app.post("/agent")
async def agent_endpoint(body: AskBody, user: dict = Depends(auth.current_user)):
    if not body.question.strip():
        raise HTTPException(400, "question is required")
    pid = _check_persona(body, user)
    m = _check_model(body)
    cid, title, history = conversations.begin_turn(user, body.conversation_id or body.thread_id, body.question, pid, m["id"])
    conv = {"conversation_id": cid, "title": title}
    try:
        run = _get_runner()
        lg = _engine["name"] == "langgraph"
        # LangGraph: memory comes from the checkpointer (thread "{user_id}:{cid}"); plain engine: replay stored turns
        args = (body.question, [], cid, pid) if lg else (body.question, history, pid)
        kw = {"model": m} if lg else {}

        def traced():
            with observability.turn(body.question, user, pid, cid, _engine["name"], m["provider"], m["id"]) as t:
                res = run(*args, **kw)
                res.setdefault("model", m["id"])
                res.setdefault("provider", m["provider"])
                t.finish(res)
                if t.trace_id:
                    res["trace_id"] = t.trace_id
                return res

        res = await asyncio.to_thread(_principal_ctx(user).run, traced)
        conversations.finish_turn(cid, res)
        return {**res, **conv}
    except Exception as e:  # surface model/API errors to the UI instead of a bare 500
        res = {"answer": f"Agent error: {e}", "steps": [], "sources": [], "error": "agent_failed"}
        conversations.finish_turn(cid, res)
        return JSONResponse({**res, **conv}, status_code=200)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


@app.post("/agent/stream")
async def agent_stream_endpoint(body: AskBody, user: dict = Depends(auth.current_user)):
    """Same agent as /agent, but sent as server-sent events while it works:
    start, step (a tool is called), result (the tool finished), token (answer words), done (full result).
    It makes the same model calls as /agent, so it costs nothing extra."""
    if not body.question.strip():
        raise HTTPException(400, "question is required")
    pid = _check_persona(body, user)
    m = _check_model(body)
    cid, title, history = conversations.begin_turn(user, body.conversation_id or body.thread_id, body.question, pid, m["id"])
    stream = _engine["stream"]
    if _engine["name"] == "langgraph":
        raw = lambda: stream(body.question, [], cid, pid, model=m)  # noqa: E731
    else:
        raw = lambda: stream(body.question, history, pid)  # noqa: E731
    saved = {"done": False}
    steps: list[dict] = []  # the trace as the UI showed it live (ids, rows, passages), stored with the reply

    def save(res: dict) -> None:
        if not saved["done"]:
            saved["done"] = True
            conversations.finish_turn(cid, {"persona": pid, "model": m["id"], "provider": m["provider"], **res}, steps)

    def events():
        with observability.turn(body.question, user, pid, cid, _engine["name"], m["provider"], m["id"]) as t:
            for ev in raw():
                kind = ev.get("type")
                if kind in ("start", "done"):
                    ev.setdefault("model", m["id"])
                    ev.setdefault("provider", m["provider"])
                    ev.update(conversation_id=cid, title=title)
                if kind == "step":
                    steps.append({k: ev.get(k) for k in ("id", "tool", "args")})
                elif kind == "result":
                    for st in reversed(steps):
                        if st["tool"] == ev.get("tool") and "done" not in st:
                            st.update(done=True, **{k: ev[k] for k in ("rows", "passages", "error", "masked") if k in ev})
                            break
                if kind == "done":
                    t.finish(ev)
                    ev["trace_id"] = t.trace_id
                    save(ev)
                yield ev

    ctx = _principal_ctx(user)  # every step runs in the same context: principal + trace span survive thread hops

    def generate():
        try:
            it = ctx.run(events)
            while True:
                try:
                    ev = ctx.run(next, it)
                except StopIteration:
                    break
                yield _sse(ev)
        except Exception as e:  # tell the client instead of silently cutting the stream
            save({"answer": "", "error": "agent_failed", "message": f"Agent error: {e}"})
            yield _sse({"type": "error", "message": f"Agent error: {e}"})
        finally:  # client stopped or disconnected before `done`
            save({"answer": "", "error": "stopped", "message": "Stopped before the agent finished."})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---- small JSON APIs for the UI ---------------------------------------------------------------
@app.get("/health")
def health():
    return {"ok": True, "gemini_key": embeddings.available(), "agent_engine": _engine["name"] or config.AGENT_ENGINE, "prompt_cache": prompt_cache.status(),"chat_model": config.CHAT_MODEL, "embed_model": config.EMBED_MODEL}


@app.get("/api/documents")
def api_documents(user: dict = Depends(auth.current_user)):
    # was unauthenticated and unfiltered (listed every document incl. confidential ones); now scoped like list_documents
    return guard.call("list_documents", {}, _p(user)).get("documents", [])


@app.get("/api/documents/{name}/file")
def api_document_file(name: str, user: dict = Depends(auth.current_user)):
    if not guard.resolve(_p(user)).can_doc(name):
        raise HTTPException(404, "not found")
    path = config.DOCS_DIR / name
    if path.parent != config.DOCS_DIR or not path.exists() or path.suffix != ".pdf":
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="application/pdf")


def _p(user: dict) -> guard.Principal:
    return guard.Principal(user["id"], user["roles"], user["attributes"])


@app.get("/api/search")
def api_search(q: str, k: int = 5, user: dict = Depends(auth.current_user)):
    return guard.call("search_docs", {"query": q, "k": k}, _p(user)).get("results", [])


@app.get("/api/tables")
def api_tables(user: dict = Depends(auth.current_user)):
    return guard.call("list_tables", {}, _p(user)).get("tables", [])


@app.get("/api/tables/{name}")
def api_table(name: str, user: dict = Depends(auth.current_user)):
    info = guard.call("describe_table", {"table": name, "sample_rows": 0}, _p(user))
    if "error" in info:
        raise HTTPException(404, info["error"])
    info["rows"] = guard.call("run_sql", {"sql": f'SELECT * FROM "{name}"', "max_rows": 100}, _p(user))
    return info


@app.get("/api/models")
def api_models(_: dict = Depends(auth.current_user)):
    """Chat models for the UI picker: live Groq models with tool calling (cached 10 min) + the Gemini model."""
    return model_registry.list_models()


@app.get("/api/models/default")
def api_model_default(_: dict = Depends(auth.current_user)):
    return model_registry.default_model()


@app.get("/api/personas")
def api_personas():
    return personas.load_personas()


@app.get("/api/skills")
def api_skills():
    return agent.load_skills()


@app.get("/api/tools")
def api_tools():
    """The agent's tools (name, description, inputs, source) and which personas may use each one."""
    people = personas.load_personas()
    out = []
    for d in agent._decl_all().function_declarations:
        props = (d.parameters.properties if d.parameters and d.parameters.properties else {}) or {}
        required = set((d.parameters.required if d.parameters and d.parameters.required else []) or [])
        inputs = [
            {
                "name": n,
                "type": str(getattr(getattr(p, "type", None), "value", getattr(p, "type", "")) or "").lower(),
                "description": getattr(p, "description", None) or "",
                "required": n in required,
            }
            for n, p in props.items()
        ]
        out.append(
            {
                "name": d.name,
                "description": d.description or "",
                "source": "Documents" if d.name in personas.DOC_TOOLS else "Database",
                "inputs": inputs,
                "personas": [p["name"] for p in people if d.name in p["tools"]],
            }
        )
    return out


@app.post("/api/ingest")
async def api_ingest(_: dict = Depends(auth.require_admin)):
    return await asyncio.to_thread(ingest.ingest, lambda *_: None)


# ---- semantic layer (app/semantic_layer.py): every read is filtered by the caller's RBAC scope -------------------
def _scope(user: dict):
    if guard.MODE == "off":
        return None
    sc = guard.resolve(_p(user))
    if not sc.resolved:
        raise HTTPException(403, guard.DENIAL)
    return sc


class YamlBody(BaseModel):
    yaml: str


@app.get("/api/semantic/tables")
def api_semantic_tables(q: str, k: int = 3, user: dict = Depends(auth.current_user)):
    return guard.call("find_relevant_tables", {"question": q, "k": k}, _p(user))


@app.get("/api/semantic/catalog")
def api_semantic_catalog(user: dict = Depends(auth.current_user)):
    return semantic_layer.get_catalog(_scope(user))


@app.get("/api/semantic/graph")
def api_semantic_graph(user: dict = Depends(auth.current_user)):
    return semantic_layer.get_graph(_scope(user))


@app.get("/api/semantic/tables/{table}/yaml", response_class=PlainTextResponse)
def api_semantic_table_yaml(table: str, user: dict = Depends(auth.current_user)):
    text = semantic_layer.get_table_yaml(table, _scope(user))
    if text is None:
        raise HTTPException(404, guard.DENIAL)
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


@app.put("/api/semantic/tables/{table}/yaml")
async def api_semantic_table_yaml_put(table: str, body: YamlBody, _: dict = Depends(auth.require_admin)):
    try:
        return await asyncio.to_thread(semantic_layer.save_table_yaml, table, body.yaml)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/semantic/rebuild")
async def api_semantic_rebuild(refresh: bool = False, neo4j: bool = True, _: dict = Depends(auth.require_admin)):
    return await asyncio.to_thread(semantic_layer.build, refresh=refresh, use_neo4j=neo4j)


# ---- UI + MCP routes ----------------------------------------------------------------------------
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"  # the React UI (web/), once built


@app.get("/")
def index():
    return FileResponse((WEB_DIST if (WEB_DIST / "index.html").exists() else config.UI_DIR) / "index.html")


if config.UI_DIR.exists():
    app.mount("/ui", StaticFiles(directory=config.UI_DIR), name="ui")

# FastMCP's streamable-HTTP app serves exactly one route, /mcp. Adding its routes to this app keeps the
# MCP endpoint at /mcp (no trailing-slash redirect) next to everything else.
# The /mcp route is wrapped in McpAuthASGI: per-user bearer token -> guard.current_principal for the whole request.
for _route in mcp.streamable_http_app().routes:
    if getattr(_route, "path", None) == "/mcp":
        _route.app = mcp_auth.McpAuthASGI(_route.app)
    app.router.routes.append(_route)


@app.get("/{spa_path:path}", include_in_schema=False)
def spa(spa_path: str):
    """Serve web/dist files; any other non-API path gets index.html so React Router can handle it."""
    if not (WEB_DIST / "index.html").exists() or spa_path.startswith(("api/", "agent", "mcp", "health", "docs", "redoc", "openapi.json")):
        raise HTTPException(404, "not found")
    f = (WEB_DIST / spa_path).resolve()
    if f.is_file() and f.is_relative_to(WEB_DIST.resolve()):
        return FileResponse(f)
    return FileResponse(WEB_DIST / "index.html")
