"""LangGraph version of the /agent endpoint.

Same job as app/agent.py (a hand-written loop), expressed as an explicit graph:

            +-------+   tool calls?   +-------+
   START -> | agent | --------------> | tools | --+
            +-------+ <---------------+-------+   |
                |  no tool calls                   |
                v                                  |
               END      (loop until done) <--------+

What it reuses unchanged:  app/retrieval.py (all retrieval), app/agent.system_prompt() (skills playbooks).
What LangGraph adds:       explicit state + nodes/edges, a checkpointer (conversation memory per thread_id,
                           persisted in data/checkpoints.sqlite by SqliteSaver; thread_id = "{user_id}:{conversation_id}"),
                           a recursion limit as the step cap, and a graph you can draw.
Response shape is identical to agent.run_agent, so the UI and /agent API do not change.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from . import agent as plain_agent  # system_prompt() / skills only
from . import config, db, embeddings, guard, personas, prompt_cache, retrieval  # noqa: F401
from . import models as model_registry

MAX_STEPS = plain_agent.MAX_STEPS
MAX_TOOL_CHARS = plain_agent.MAX_TOOL_CHARS


def _out(result: Any) -> tuple[str, Any]:
    """Tools return (text for the model, raw object for our step/source trace)."""
    s = json.dumps(result, default=str)
    return (s if len(s) <= MAX_TOOL_CHARS else s[:MAX_TOOL_CHARS] + ' ..."[truncated]"'), result


# ------------------------------------------------------------------ tools
# Thin wrappers over app/retrieval.py: the SAME functions the /mcp server exposes.
@tool(response_format="content_and_artifact")
def search_docs(query: str, k: int = 5):
    """Search the policy PDFs (returns, shipping SLA, pricing, support, warranty) with hybrid vector+keyword
    search. Returns passages with citations. Use for any rule, window, fee, SLA, discount or warranty question."""
    return _out(guard.call("search_docs", {"query": query, "k": int(k or 5)}))


@tool(response_format="content_and_artifact")
def list_documents():
    """List the policy documents with page counts."""
    return _out(guard.call("list_documents", {}))


@tool(response_format="content_and_artifact")
def get_document_page(doc: str, page: int):
    """Read the full text of one page of a policy document (doc = filename like 02_shipping_and_delivery_sla.pdf)."""
    return _out(guard.call("get_document_page", {"doc": doc, "page": int(page)}))


@tool(response_format="content_and_artifact")
def find_relevant_tables(question: str, k: int = 3):
    """Semantic layer: the tables relevant to a data question, with descriptions, relevant columns and join keys
    (e.g. orders.order_id = shipments.order_id). Call this before writing SQL."""
    return _out(guard.call("find_relevant_tables", {"question": question, "k": int(k or 3)}))


@tool(response_format="content_and_artifact")
def list_tables(question: str = ""):
    """List database tables with row counts. With a question, returns only the relevant tables (semantic layer)."""
    return _out(guard.call("list_tables", {"question": question} if question else {}))


@tool(response_format="content_and_artifact")
def describe_table(table: str):
    """Columns, foreign keys and sample rows for a table. Call before writing SQL."""
    return _out(guard.call("describe_table", {"table": table}))


@tool(response_format="content_and_artifact")
def run_sql(sql: str):
    """Run ONE read-only SQLite SELECT. Late delivery = shipments.transit_business_days - shipments.sla_days > 0."""
    return _out(guard.call("run_sql", {"sql": sql}))


TOOLS = [search_docs, list_documents, get_document_page, find_relevant_tables, list_tables, describe_table, run_sql]

# ------------------------------------------------------------------ graph
_graphs: dict[tuple, Any] = {}  # one compiled graph per (persona, provider, model)


def _make_checkpointer():
    """SqliteSaver in its own file (next to app.db, so tests get a temp one), so memory survives restarts.
    One shared connection: SqliteSaver serialises access with its own lock, and every graph run here is sync
    (/agent runs invoke() in a worker thread, /agent/stream iterates graph.stream() in Starlette's threadpool), so
    the sync saver fits both. Falls back to in-process MemorySaver if the package is missing."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = os.getenv("CHECKPOINT_DB_PATH", "").strip() or str(Path(db.APP_DB_PATH).parent / "checkpoints.sqlite")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        saver = SqliteSaver(conn)
        saver.setup()
        return saver
    except Exception as e:
        print(f"agent_graph: SqliteSaver unavailable ({type(e).__name__}: {e}); memory is in-process only", flush=True)
        return MemorySaver()


_memory = _make_checkpointer()  # conversation memory per thread_id (SmartHub uses a Postgres checkpointer)
MAX_HISTORY_MSGS = 16  # earlier-turn messages (questions + final answers) sent to the model each turn


def delete_thread(tid: str) -> None:
    """Remove every checkpoint of a thread (called when a conversation is deleted)."""
    _memory.delete_thread(tid)


def _llm_view(msgs: list) -> list:
    """What the model sees: earlier turns as plain text (questions and final answers, last MAX_HISTORY_MSGS),
    the current turn in full. Dropping earlier tool calls lets one thread switch persona or provider mid-conversation
    (providers reject each other's tool-call histories, and a new persona may not have the old persona's tools), and
    it also heals a turn that was cut off mid tool loop. The checkpoint itself keeps everything."""
    last_h = max((i for i, m in enumerate(msgs) if isinstance(m, HumanMessage)), default=0)
    earlier: list = []
    for m in msgs[:last_h]:
        if isinstance(m, HumanMessage):
            earlier.append(HumanMessage(content=m.content))
        elif isinstance(m, AIMessage) and not m.tool_calls and _text(m):
            earlier.append(AIMessage(content=_text(m)))
    return earlier[-MAX_HISTORY_MSGS:] + list(msgs[last_h:])
_cached_llms: dict[str, Any] = {}


def _cached_llm(cache_name: str):
    """A model that reads its system prompt + tool declarations from the named prompt cache."""
    if cache_name not in _cached_llms:
        if len(_cached_llms) > 8:  # caches rotate with the TTL; keep this small
            _cached_llms.clear()
        _cached_llms[cache_name] = ChatGoogleGenerativeAI(
            model=config.CHAT_MODEL, api_key=config.GEMINI_API_KEY, temperature=0.2, cached_content=cache_name
        )
    return _cached_llms[cache_name]


def _base_llm(model: dict):
    """Chat model for a {id, provider} dict. Groq and Gemini both take the same LangChain tools, so the
    RBAC-wrapped tools (guard.call) are used unchanged with either provider."""
    if model["provider"] == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(model=model["id"], api_key=model_registry.groq_key(), temperature=0.2, max_retries=2)
    return ChatGoogleGenerativeAI(model=model["id"], api_key=config.GEMINI_API_KEY, temperature=0.2)


def build_graph(persona_id: str | None = None, model: dict | None = None):
    """Compile (once per persona + model) the agent graph. Nodes: agent (LLM with the persona's tools bound) and
    tools (executes only those tools: anything else is unknown to the ToolNode and is refused)."""
    p = personas.get_persona(persona_id)
    model = model or model_registry.gemini_model()
    key = (p["id"], model["provider"], model["id"])
    if key in _graphs:
        return _graphs[key]

    tools = [t for t in TOOLS if t.name in p["tools"]]
    llm = _base_llm(model).bind_tools(tools)
    use_cache = model["provider"] == "gemini" and model["id"] == config.CHAT_MODEL  # Gemini prompt caching only
    decl = plain_agent._decl(p["tools"])  # the same tool declarations, as the TTL cache stores them

    def agent_node(state: MessagesState):
        # Built on every turn, NOT once per graph: the prompt lists only the tables the CURRENT user can see, and this
        # compiled graph is shared by all users of a persona + model.
        prompt_text = plain_agent.system_prompt(p)
        system = SystemMessage(content=prompt_text)
        # Stable prefix (system prompt + tools) from the TTL prompt cache when available. A cached request must not
        # also carry the system message or bound tools, so it uses a plain model pointing at the cache.
        name = prompt_cache.get(p, prompt_text, decl) if use_cache else None
        if name:
            try:
                msg = _cached_llm(name).invoke(_llm_view(state["messages"]))
                msg.additional_kwargs["via_prompt_cache"] = True
                return {"messages": [msg]}
            except Exception:
                prompt_cache.invalidate(p["id"])  # cache gone/expired early: fall through to the full prompt
        return {"messages": [llm.invoke([system, *_llm_view(state["messages"])])]}

    g = StateGraph(MessagesState)
    g.add_node("agent", agent_node)
    g.add_node("tools", ToolNode(tools))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})  # tool calls? run them : finish
    g.add_edge("tools", "agent")  # after tools, think again
    _graphs[key] = g.compile(checkpointer=_memory)
    return _graphs[key]


def graph_mermaid(persona_id: str | None = None) -> str:
    """Mermaid diagram of the graph, for docs and slides."""
    return build_graph(persona_id).get_graph().draw_mermaid()


# ------------------------------------------------------------------ run
def _text(msg: AIMessage) -> str:
    c = msg.content
    if isinstance(c, str):
        return c.strip()
    return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c).strip()


STEP_LIMIT_ANSWER = "I could not finish within the step limit. Try a narrower question."


def _chunk_text(chunk) -> str:
    """Text of a streamed chunk (no stripping: whitespace between tokens matters)."""
    c = chunk.content
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in c)
    return ""


def _no_key(p: dict, model: dict | None = None) -> dict:
    model = model or model_registry.gemini_model()
    env = "GROQ_API_KEY" if model["provider"] == "groq" else "GEMINI_API_KEY"
    return {
        "answer": f"The agent needs an API key for {model['provider']}. Add {env} to the .env file and restart the server. "
        "(The /mcp tools still work without it, using keyword search.)",
        "steps": [], "sources": [], "error": "no_api_key", "engine": "langgraph", "persona": p["id"],
        "model": model["id"], "provider": model["provider"],
    }


def _has_key(model: dict) -> bool:
    return bool(model_registry.groq_key()) if model["provider"] == "groq" else embeddings.available()


def _prepare(question: str, history: list[dict] | None, thread_id: str | None, persona: str | None, model: dict):
    """Persona, compiled graph, thread id, input messages and run config, shared by run_agent and stream_agent."""
    p = personas.get_persona(persona)
    graph = build_graph(p["id"], model)
    pr = guard.current_principal.get()
    # One checkpoint thread per conversation: "{user_id}:{conversation_id}". Persona and model may change between
    # turns: the graph compiled for THIS turn's persona binds only its tools (ToolNode refuses others, guard.call
    # applies RBAC on every call), and _llm_view strips earlier tool calls so any provider can read the history.
    tid = f"{pr.user_id if pr else 'anon'}:{thread_id}" if thread_id else f"adhoc-{uuid.uuid4()}"
    msgs: list = []
    if not thread_id:
        for h in (history or [])[-8:]:
            cls = HumanMessage if h.get("role") == "user" else AIMessage
            msgs.append(cls(content=h.get("text", "")))
    msgs.append(HumanMessage(content=question))
    cfg = {"configurable": {"thread_id": tid}, "recursion_limit": MAX_STEPS * 2 + 1}
    return p, graph, tid, msgs, cfg


def _build_result(turn: list, p: dict, thread_id: str | None, tid: str, model: dict | None = None) -> dict:
    """Trace (steps, sources, usage) and answer for ONE turn: the messages after the last human message."""
    by_id = {m.tool_call_id: m for m in turn if isinstance(m, ToolMessage)}
    steps, sources = [], {}
    for m in turn:
        if not isinstance(m, AIMessage):
            continue
        for tc in m.tool_calls or []:
            step = {"tool": tc["name"], "args": tc["args"]}
            tm = by_id.get(tc["id"])
            raw = getattr(tm, "artifact", None) if tm else None
            if tc["name"] == "run_sql" and isinstance(raw, dict):
                step["rows"], step["error"] = raw.get("row_count"), raw.get("error")
            if tc["name"] == "search_docs" and isinstance(raw, dict):
                for r in raw.get("results", []):
                    sources.setdefault(r["citation"], {"citation": r["citation"], "doc": r["doc"], "page": r["page"], "snippet": r["text"][:240]})
            steps.append(step)

    usage = {"calls": 0, "prompt_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
    for m in turn:
        if isinstance(m, AIMessage) and m.usage_metadata:
            usage["calls"] += 1
            usage["prompt_tokens"] += m.usage_metadata.get("input_tokens", 0)
            usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
            usage["cached_tokens"] += (m.usage_metadata.get("input_token_details") or {}).get("cache_read", 0)
    via_cache = any(isinstance(m, AIMessage) and m.additional_kwargs.get("via_prompt_cache") for m in turn)

    final = next((m for m in reversed(turn) if isinstance(m, AIMessage) and not m.tool_calls), None)
    return {"answer": _text(final) if final else "", "steps": steps, "sources": list(sources.values()),
            "engine": "langgraph", "persona": p["id"], "thread_id": thread_id or tid,
            "model": (model or {}).get("id"), "provider": (model or {}).get("provider"),
            "usage": {**usage, "prompt_cache": via_cache}}


def run_agent(
    question: str, history: list[dict] | None = None, thread_id: str | None = None, persona: str | None = None,
    model: dict | None = None,
) -> dict:
    """Same contract as agent.run_agent. If thread_id is given, memory comes from the checkpointer and
    `history` is ignored; otherwise a fresh thread is used and `history` (text turns) is replayed.
    `model` is a {id, provider} dict from app/models.py (default: the Gemini model)."""
    p = personas.get_persona(persona)
    model = model or model_registry.gemini_model()
    if not _has_key(model):
        return _no_key(p, model)
    p, graph, tid, msgs, cfg = _prepare(question, history, thread_id, persona, model)
    try:
        state = graph.invoke({"messages": msgs}, cfg)
    except Exception as e:
        if "recursion" in str(e).lower():
            return {"answer": STEP_LIMIT_ANSWER, "steps": [], "sources": [], "engine": "langgraph", "persona": p["id"],
                    "model": model["id"], "provider": model["provider"]}
        raise
    all_msgs = state["messages"]
    start = max(i for i, m in enumerate(all_msgs) if isinstance(m, HumanMessage))
    return _build_result(all_msgs[start + 1:], p, thread_id, tid, model)


def _tool_result_event(m: ToolMessage) -> dict:
    raw = getattr(m, "artifact", None)
    ev = {"type": "result", "tool": m.name}
    if isinstance(raw, dict):
        if m.name == "run_sql":
            ev["rows"], ev["error"] = raw.get("row_count"), raw.get("error")
        elif m.name == "search_docs":
            ev["passages"] = len(raw.get("results", []))
        if raw.get("error") and not ev.get("error"):
            ev["error"] = raw["error"]
    return ev


def stream_agent(
    question: str, history: list[dict] | None = None, thread_id: str | None = None, persona: str | None = None,
    model: dict | None = None,
):
    """The same run as run_agent, as a generator of events for /agent/stream:

      start -> ( token* -> step -> result )* -> token* -> done

    `token` events are the model's words as they are written; `step` fires when the model asks for a tool,
    `result` when the tool has finished; `done` carries the full result (same as run_agent). Tokens written
    before a `step` were a draft: clients clear the draft when a step arrives.
    Streaming costs nothing extra: it is the same model calls, delivered as they happen.
    """
    p = personas.get_persona(persona)
    model = model or model_registry.gemini_model()
    if not _has_key(model):
        yield {"type": "done", **_no_key(p, model)}
        return
    p, graph, tid, msgs, cfg = _prepare(question, history, thread_id, persona, model)
    yield {"type": "start", "persona": p["id"], "engine": "langgraph", "model": model["id"], "provider": model["provider"]}
    turn: list = []
    try:
        for mode, payload in graph.stream({"messages": msgs}, cfg, stream_mode=["updates", "messages"]):
            if mode == "messages":
                chunk, meta = payload
                if meta.get("langgraph_node") == "agent":
                    text = _chunk_text(chunk)
                    if text:
                        yield {"type": "token", "text": text}
            elif mode == "updates":
                for out in payload.values():
                    for m in (out.get("messages", []) if isinstance(out, dict) else []):
                        turn.append(m)
                        if isinstance(m, AIMessage):
                            for tc in m.tool_calls or []:
                                yield {"type": "step", "tool": tc["name"], "args": tc["args"], "id": tc["id"]}
                        elif isinstance(m, ToolMessage):
                            yield _tool_result_event(m)
    except Exception as e:
        if "recursion" in str(e).lower():
            yield {"type": "done", "answer": STEP_LIMIT_ANSWER, "steps": [], "sources": [], "engine": "langgraph",
                   "persona": p["id"], "model": model["id"], "provider": model["provider"]}
            return
        raise
    yield {"type": "done", **_build_result(turn, p, thread_id, tid, model)}
