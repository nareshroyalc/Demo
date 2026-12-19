"""Auth + data-driven RBAC tests. No LLM, no embeddings: runs on a temp app DB and BM25 keyword search."""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                  MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import agent, agent_graph, db, guard, mcp_server, personas  # noqa: E402,F401
from app.main import app  # noqa: E402

client = TestClient(app)
PW = os.environ["DEMO_USER_PASSWORD"]


def login(email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()


def hdr(email):
    return {"Authorization": f"Bearer {login(email)['access_token']}"}


def principal(email):
    with db.session() as s:
        u = s.query(db.User).filter_by(email=email).one()
        return guard.Principal(u.id, [])


EAST, ANALYST, VIEWER, ADMIN = (f"{x}@brightline.demo" for x in ("support.east", "analyst", "viewer", "admin"))


# ---------------------------------------------------------------- auth
def test_register_login_me_refresh_logout():
    r = client.post("/api/auth/register", json={"email": "New@Example.com", "password": "longenough1"})
    assert r.status_code == 201 and r.json()["roles"] == ["viewer"]
    assert client.post("/api/auth/register", json={"email": "new@example.com", "password": "longenough1"}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "new@example.com", "password": "wrong-pass"}).status_code == 401
    t = client.post("/api/auth/login", json={"email": "new@example.com", "password": "longenough1"}).json()
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {t['access_token']}"}).json()
    assert me["roles"] == ["viewer"] and not me["is_admin"] and "data-analyst" not in me["personas"]
    t2 = client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert t2.status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401  # reuse
    assert client.post("/api/auth/refresh", json={"refresh_token": t2.json()["refresh_token"]}).status_code == 401  # family revoked


def test_jwt_required_and_persona_and_admin_rbac():
    assert client.post("/agent", json={"question": "hi"}).status_code == 401
    assert client.post("/agent", json={"question": "hi", "persona": "data-analyst"}, headers=hdr(VIEWER)).status_code == 403
    assert client.get("/api/admin/users", headers=hdr(EAST)).status_code == 403
    assert client.get("/api/admin/users", headers=hdr(ADMIN)).status_code == 200


# ---------------------------------------------------------------- SQL guard
def rows(email, sql):
    return guard.call("run_sql", {"sql": sql}, principal(email))


def test_row_scope_and_bypass_attempts():
    east = rows(EAST, "SELECT region, COUNT(*) FROM customers GROUP BY region")
    assert east["rows"] == [["East", 11]]
    for sql in [
        "SELECT c.region FROM orders o JOIN customers c ON c.customer_id = o.customer_id",  # join
        "SELECT region FROM customers WHERE customer_id IN (SELECT customer_id FROM customers)",  # subquery
        "WITH x AS (SELECT * FROM customers) SELECT region FROM x",  # CTE
        "SELECT region FROM customers UNION ALL SELECT region FROM orders",  # UNION
        "SELECT region FROM customers -- WHERE region='East'\n UNION SELECT region FROM customers /* all */",  # comments
    ]:
        r = rows(EAST, sql)
        assert "error" not in r, (sql, r)
        assert {row[0] for row in r["rows"]} <= {"East"}, sql
    t = rows(EAST, "SELECT COUNT(*) FROM support_tickets t JOIN customers c ON c.customer_id=t.customer_id WHERE c.region <> 'East'")
    assert t["rows"] == [[0]]  # via-table scope on child tables
    for bad in ["PRAGMA table_info(customers)", "ATTACH 'x.db' AS x", "SELECT 1; SELECT * FROM customers",
                "DELETE FROM customers", "SELECT * FROM sqlite_master", "WITH customers AS (SELECT 1) SELECT * FROM customers",
                "SELECT * FROM temp.customers"]:
        assert "error" in rows(EAST, bad), bad
    assert rows(VIEWER, "SELECT * FROM customers") == {"error": guard.DENIAL}


def test_masking_before_llm():
    r = rows(ANALYST, "SELECT name, region FROM customers WHERE name LIKE 'A%'")
    assert r["rows"] == [] or all(v[0] == guard.MASK for v in r["rows"])  # cannot even filter on the real value
    r = rows(ANALYST, "SELECT name, tier FROM customers LIMIT 3")
    assert all(v[0] == guard.MASK for v in r["rows"]) and len(r["rows"]) == 3
    d = guard.call("describe_table", {"table": "customers"}, principal(ANALYST))
    assert all(s["name"] == guard.MASK for s in d["sample_rows"])
    assert rows(ADMIN, "SELECT name FROM customers LIMIT 1")["rows"][0][0] != guard.MASK


def test_document_filter():
    p = principal(VIEWER)
    docs = {d["doc"] for d in guard.call("list_documents", {}, p)["documents"]}
    assert docs and all(not d.startswith(("03", "04")) for d in docs)
    res = guard.call("search_docs", {"query": "discount pricing policy volume tiers", "k": 10}, p)["results"]
    assert all(not r["doc"].startswith(("03", "04")) for r in res)
    assert guard.call("get_document_page", {"doc": "03_pricing_and_discount_policy.pdf", "page": 1}, p) == {"error": guard.DENIAL}
    assert "error" not in guard.call("get_document_page", {"doc": "03_pricing_and_discount_policy.pdf", "page": 1}, principal(ADMIN))


# ---------------------------------------------------------------- wrapper contract, versioning, fail-closed
def test_every_tool_is_wrapped(monkeypatch):
    assert set(guard.TOOLS) == set(personas.ALL_TOOLS) and all(getattr(f, "__guarded__", False) for f in guard.TOOLS.values())
    monkeypatch.setattr(guard, "resolve", lambda p: guard.DENY_ALL)  # deny-all: every path must return the fixed text
    args = {"search_docs": {"query": "x"}, "list_documents": {}, "get_document_page": {"doc": "a", "page": 1},
            "list_tables": {}, "find_relevant_tables": {"question": "x"}, "describe_table": {"table": "customers"}, "run_sql": {"sql": "SELECT 1"}}
    for t in agent_graph.TOOLS:
        assert guard.DENIAL in t.invoke(args[t.name])
    for n, a in args.items():
        assert agent._dispatch(n, a) == {"error": guard.DENIAL}
        assert getattr(mcp_server, n)(**a) == {"error": guard.DENIAL}


def test_policy_change_without_restart_and_db_error_denies(monkeypatch):
    h = hdr(ADMIN)
    v0 = db.current_version(db.session())
    r = client.post("/api/admin/policies/masks", json={"role": "support_agent", "table_name": "customers", "column_name": "tier"}, headers=h)
    assert r.status_code == 201 and db.current_version(db.session()) > v0
    assert rows(EAST, "SELECT tier FROM customers LIMIT 1")["rows"][0][0] == guard.MASK
    client.delete(f"/api/admin/policies/masks/{r.json()['id']}", headers=h)
    assert rows(EAST, "SELECT tier FROM customers LIMIT 1")["rows"][0][0] != guard.MASK
    assert client.get("/api/admin/audit?event_type=MASK", headers=h).json()

    def boom():
        raise RuntimeError("db down")

    admin = principal(ADMIN)
    monkeypatch.setattr(db, "session", boom)
    assert guard.call("run_sql", {"sql": "SELECT 1"}, admin) == {"error": guard.DENIAL}
