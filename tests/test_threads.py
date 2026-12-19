"""Conversations (threads) + LangGraph checkpointer memory. No network: the chat model is a local fake."""
import json
import os
import tempfile

_tmp = tempfile.mkdtemp()
for k, v in dict(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                 MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32,
                 SEMANTIC_GRAPH="memory", SEMANTIC_QDRANT="off").items():
    os.environ.setdefault(k, v)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from app import agent_graph, db, main  # noqa: E402
from app import models as model_registry  # noqa: E402

client = TestClient(main.app)
PW = os.environ["DEMO_USER_PASSWORD"]
FAKE = {"id": "fake-memory-model", "provider": "groq", "label": "Fake"}


class MemoryEcho(BaseChatModel):
    """Answers with what it can see: the number of questions and the first one (proves checkpointer memory)."""

    def bind_tools(self, tools, **kw):  # noqa: ANN001
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):  # noqa: ANN001
        qs = [m.content for m in messages if isinstance(m, HumanMessage)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"I see {len(qs)} questions; first: {qs[0]}"))])

    @property
    def _llm_type(self) -> str:
        return "memory-echo"


@pytest.fixture
def fake_llm(monkeypatch):
    monkeypatch.setattr(agent_graph, "_base_llm", lambda model: MemoryEcho())
    monkeypatch.setattr(agent_graph, "_has_key", lambda model: True)
    monkeypatch.setattr(model_registry, "resolve", lambda mid: FAKE)
    monkeypatch.setitem(main._engine, "name", "langgraph")
    monkeypatch.setitem(main._engine, "run", agent_graph.run_agent)
    monkeypatch.setitem(main._engine, "stream", agent_graph.stream_agent)


def hdr(email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


A, B = "analyst@brightline.demo", "viewer@brightline.demo"


def test_checkpointer_is_sqlite():
    from langgraph.checkpoint.sqlite import SqliteSaver

    assert isinstance(agent_graph._memory, SqliteSaver)


def test_conversation_crud():
    h = hdr(A)
    c = client.post("/api/conversations", json={}, headers=h)
    assert c.status_code == 201 and c.json()["title"] == "New chat"
    cid = c.json()["id"]
    assert any(x["id"] == cid for x in client.get("/api/conversations", headers=h).json())
    r = client.patch(f"/api/conversations/{cid}", json={"title": "Late orders"}, headers=h)
    assert r.status_code == 200 and r.json()["title"] == "Late orders"
    g = client.get(f"/api/conversations/{cid}", headers=h).json()
    assert g["title"] == "Late orders" and g["messages"] == []
    assert client.delete(f"/api/conversations/{cid}", headers=h).status_code == 204
    assert client.get(f"/api/conversations/{cid}", headers=h).status_code == 404
    assert client.get("/api/conversations").status_code == 401


def test_per_user_isolation(fake_llm):
    ha, hb = hdr(A), hdr(B)
    cid = client.post("/api/conversations", json={"title": "mine"}, headers=ha).json()["id"]
    assert client.get(f"/api/conversations/{cid}", headers=hb).status_code == 404
    assert client.patch(f"/api/conversations/{cid}", json={"title": "x"}, headers=hb).status_code == 404
    assert client.delete(f"/api/conversations/{cid}", headers=hb).status_code == 404
    assert all(x["id"] != cid for x in client.get("/api/conversations", headers=hb).json())
    assert client.post("/agent", json={"question": "hi", "conversation_id": cid}, headers=hb).status_code == 404
    assert client.post("/agent/stream", json={"question": "hi", "conversation_id": cid}, headers=hb).status_code == 404
    assert client.get(f"/api/conversations/{cid}", headers=ha).json()["messages"] == []  # nothing leaked in


def _stream(h, body):
    r = client.post("/agent/stream", json=body, headers=h)
    assert r.status_code == 200, r.text
    return [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]


def test_memory_persistence_and_title(fake_llm):
    h = hdr(A)
    r1 = client.post("/agent", json={"question": "My name is Ravi and I track late shipments weekly"}, headers=h).json()
    cid = r1["conversation_id"]
    assert r1["title"] == "My name is Ravi and I..." and "1 questions" in r1["answer"]

    # second turn, streamed, with a different persona: same checkpoint thread, so the first question is remembered
    me = client.get("/api/auth/me", headers=h).json()
    other = next(p for p in me["personas"] if p != r1["persona"])
    evs = _stream(h, {"question": "What is my name?", "conversation_id": cid, "persona": other})
    start, done = evs[0], evs[-1]
    assert start["type"] == "start" and start["conversation_id"] == cid and start["title"] == r1["title"]
    assert done["type"] == "done" and done["conversation_id"] == cid
    assert "2 questions" in done["answer"] and "My name is Ravi" in done["answer"]

    tid = f"{me['id']}:{cid}"
    assert agent_graph._memory.get_tuple({"configurable": {"thread_id": tid}}) is not None

    g = client.get(f"/api/conversations/{cid}", headers=h).json()
    assert [m["role"] for m in g["messages"]] == ["user", "assistant", "user", "assistant"]
    assert g["messages"][3]["meta"]["persona"] == other and "steps" in g["messages"][3]["meta"]
    assert g["persona"] == other

    assert client.delete(f"/api/conversations/{cid}", headers=h).status_code == 204
    assert agent_graph._memory.get_tuple({"configurable": {"thread_id": tid}}) is None  # checkpoint rows gone
    with db.session() as s:
        assert s.query(db.Message).filter_by(conversation_id=cid).count() == 0
