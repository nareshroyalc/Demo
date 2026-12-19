"""Per-user MCP tokens: create/list/revoke, hash-only storage, 401s, per-user enforcement over real /mcp JSON-RPC calls.
No network, no LLM: temp app DB, BM25 keyword search."""
import json
import os
import tempfile
import threading
from datetime import timedelta

_tmp = tempfile.mkdtemp()
for k, v in dict(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                 MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32).items():
    os.environ.setdefault(k, v)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, guard, mcp_auth, mcp_server  # noqa: E402
from app.main import app  # noqa: E402

PW = os.environ["DEMO_USER_PASSWORD"]
EAST, VIEWER, ADMIN, ANALYST = (f"{x}@brightline.demo" for x in ("support.east", "viewer", "admin", "analyst"))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # runs the lifespan: the MCP session manager must be running for /mcp
        yield c


def hdr(c, email):
    r = c.post("/api/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def new_token(c, email, **body):
    r = c.post("/api/me/mcp-tokens", json={"name": f"t-{email}", **body}, headers=hdr(c, email))
    assert r.status_code == 201, r.text
    return r.json()


def mcp(c, token, tool, args=None, raw=False):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = c.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                              "params": {"name": tool, "arguments": args or {}}})
    if raw:
        return r
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


def test_create_list_revoke_shown_once_hash_only(client):
    t = new_token(client, VIEWER, expires_in_days=30)
    assert t["token"].startswith("ih_") and len(t["token"]) == 43 and t["token_prefix"] == t["token"][:8]
    listed = client.get("/api/me/mcp-tokens", headers=hdr(client, VIEWER)).json()
    assert any(x["id"] == t["id"] and x["status"] == "active" for x in listed)
    assert all("token" not in x and "token_hash" not in x for x in listed)  # shown only once
    with db.session() as s:
        row = s.get(db.McpToken, t["id"])
        assert row.token_hash == mcp_auth._sha(t["token"]) and t["token"] not in (row.token_hash, row.token_prefix)
    r = client.delete(f"/api/me/mcp-tokens/{t['id']}", headers=hdr(client, VIEWER))
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    events = client.get("/api/admin/audit?prefix=MCP_TOKEN", headers=hdr(client, ADMIN)).json()
    assert {"MCP_TOKEN_CREATED", "MCP_TOKEN_REVOKED"} <= {e["event_type"] for e in events}


def test_401_missing_bad_revoked_expired_disabled(client):
    for tok in (None, "ih_not-a-real-token", "garbage.jwt.value"):
        r = mcp(client, tok, "list_tables", raw=True)
        assert r.status_code == 401 and "error" in r.json() and r.headers["www-authenticate"].startswith("Bearer")
    t = new_token(client, EAST)
    client.delete(f"/api/me/mcp-tokens/{t['id']}", headers=hdr(client, EAST))
    assert mcp(client, t["token"], "list_tables", raw=True).status_code == 401
    t2 = new_token(client, EAST, expires_in_days=1)
    with db.session() as s:
        s.get(db.McpToken, t2["id"]).expires_at = db.utcnow() - timedelta(minutes=1)
        s.commit()
    r = mcp(client, t2["token"], "list_tables", raw=True)
    assert r.status_code == 401 and "expired" in r.json()["error"]


def test_per_user_enforcement_over_mcp(client):
    viewer = new_token(client, VIEWER)["token"]
    east = new_token(client, EAST)["token"]
    admin = new_token(client, ADMIN)["token"]
    assert mcp(client, viewer, "run_sql", {"sql": "SELECT * FROM orders"}) == {"error": guard.DENIAL}
    assert [t["table"] for t in mcp(client, viewer, "list_tables")["tables"]] == ["products"]
    regions = mcp(client, east, "run_sql", {"sql": "SELECT DISTINCT region FROM customers"})["rows"]
    assert regions == [["East"]]
    assert len(mcp(client, admin, "run_sql", {"sql": "SELECT DISTINCT region FROM customers"})["rows"]) > 1
    # semantic layer tools reuse the RBAC-filtered functions
    assert [t["table"] for t in mcp(client, viewer, "semantic_catalog")["tables"]] == ["products"]
    assert mcp(client, viewer, "table_yaml", {"table": "orders"}) == {"error": guard.DENIAL}
    assert "yaml" in mcp(client, viewer, "table_yaml", {"table": "products"})
    # a login JWT access token works as a bearer too
    jwt_tok = hdr(client, EAST)["Authorization"][7:]
    assert mcp(client, jwt_tok, "run_sql", {"sql": "SELECT DISTINCT region FROM customers"})["rows"] == [["East"]]


def test_tool_the_role_lacks_is_denied(client):
    h = hdr(client, ADMIN)
    perm = next(p for p in client.get("/api/admin/permissions?type=tool", headers=h).json() if p["key"] == "tool:run_sql")
    viewer = new_token(client, VIEWER)["token"]
    assert client.delete(f"/api/admin/roles/viewer/permissions/{perm['id']}", headers=h).status_code == 200
    try:
        assert mcp(client, viewer, "run_sql", {"sql": "SELECT 1 FROM products"}) == {"error": guard.DENIAL}
        assert "tables" in mcp(client, viewer, "list_tables")  # other tools still work
    finally:
        client.put(f"/api/admin/roles/viewer/permissions/{perm['id']}", headers=h)


def test_isolation_and_admin_list(client):
    t = new_token(client, EAST)
    assert client.delete(f"/api/me/mcp-tokens/{t['id']}", headers=hdr(client, VIEWER)).status_code == 404
    assert all(x["id"] != t["id"] for x in client.get("/api/me/mcp-tokens", headers=hdr(client, VIEWER)).json())
    assert client.get("/api/admin/mcp-tokens", headers=hdr(client, VIEWER)).status_code == 403
    rows = client.get("/api/admin/mcp-tokens", headers=hdr(client, ADMIN)).json()
    mine = next(x for x in rows if x["id"] == t["id"])
    assert mine["user_email"] == EAST and "token" not in mine and "token_hash" not in mine
    assert client.delete(f"/api/admin/mcp-tokens/{t['id']}", headers=hdr(client, ADMIN)).json()["status"] == "revoked"


def test_principal_reaches_tool_thread_and_rate_limit(client, monkeypatch):
    seen = {}
    real = guard.call

    def spy(name, args, principal=None, check_tool=None):
        seen.update(thread=threading.get_ident(), principal=guard.current_principal.get(), check_tool=check_tool)
        return real(name, args, principal, check_tool)

    monkeypatch.setattr(guard, "call", spy)
    tok = new_token(client, EAST)
    mcp(client, tok["token"], "list_documents")
    with db.session() as s:
        uid = s.query(db.User).filter_by(email=EAST).one().id
    assert seen["principal"].user_id == uid and seen["check_tool"] is True
    assert mcp_server.list_documents() is not None and guard.current_principal.get() is None  # no leak after the request
    monkeypatch.setattr(mcp_auth.config, "MCP_RATE_PER_MIN", 2)
    mcp_auth._hits.clear()
    codes = [mcp(client, tok["token"], "list_documents", raw=True).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    mcp_auth._hits.clear()
