"""Dynamic permissions: CRUD, attach/detach takes effect immediately (same token, no restart), deny by default,
admin-only APIs, idempotent seed migration, audit rows. No network, no LLM."""
import os
import tempfile

_tmp = tempfile.mkdtemp()
for k, v in dict(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                 MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32,
                 SEMANTIC_GRAPH="memory", SEMANTIC_QDRANT="off").items():
    os.environ.setdefault(k, v)

from fastapi.testclient import TestClient  # noqa: E402

from app import db, guard, permissions, personas, seed, semantic_layer  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
PW = os.environ["DEMO_USER_PASSWORD"]
ADMIN, VIEWER, ANALYST = "admin@brightline.demo", "viewer@brightline.demo", "analyst@brightline.demo"


def hdr(email, pw=PW):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def uid(email):
    with db.session() as s:
        return s.query(db.User).filter_by(email=email).one().id


def perm_id(key):
    with db.session() as s:
        return s.query(db.Permission).filter_by(key=key).one().id


def tables_of(email):
    return {t["table"] for t in guard.call("list_tables", {}, guard.Principal(uid(email), []))["tables"]}


def test_seed_migration_is_idempotent_and_preserves_access():
    with db.session() as s:
        n = s.query(db.Permission).count()
        links = s.query(db.RolePermission).count()
        held = {(rp.role, s.get(db.Permission, rp.permission_id).key) for rp in s.query(db.RolePermission)}
    assert n > 0 and ("viewer", "table:products") in held and ("data_analyst", "mask:customers.name") in held
    assert ("data_analyst", "tool:run_sql") in held and ("policy_advisor", "document:confidential") in held
    assert ("viewer", "tool:run_sql") in held  # viewer may use the generalist persona, which has run_sql
    assert permissions.migrate_legacy() is False
    seed.run()
    with db.session() as s:
        assert s.query(db.Permission).count() == n and s.query(db.RolePermission).count() == links
    assert tables_of(VIEWER) == {"products"}


def test_admin_endpoints_are_admin_only():
    h = hdr(VIEWER)
    for path in ["/api/admin/permissions", "/api/admin/role-access", "/api/admin/access/preview?role=viewer",
                 "/api/admin/personas", "/api/admin/skills", "/api/admin/audit"]:
        assert client.get(path, headers=h).status_code == 403, path
    assert client.post("/api/admin/permissions", json={"type": "custom", "resource": "x"}, headers=h).status_code == 403
    assert client.put(f"/api/admin/roles/viewer/permissions/{perm_id('table:orders')}", headers=h).status_code == 403
    assert client.get("/api/admin/permissions").status_code == 401


def test_permission_crud_and_audit():
    h = hdr(ADMIN)
    r = client.post("/api/admin/permissions", json={"type": "custom", "resource": "export:csv", "description": "CSV export"}, headers=h)
    assert r.status_code == 201 and r.json()["key"] == "custom:export:csv"
    pid = r.json()["id"]
    assert client.post("/api/admin/permissions", json={"type": "custom", "resource": "export:csv"}, headers=h).status_code == 409
    assert client.post("/api/admin/permissions", json={"type": "tool", "resource": "rm_rf"}, headers=h).status_code == 400
    assert client.post("/api/admin/permissions", json={"type": "column", "resource": "orders", "column": "nope"}, headers=h).status_code == 400
    assert client.post("/api/admin/permissions", json={"type": "row_filter", "resource": "orders", "column": "region"}, headers=h).status_code == 400
    found = client.get("/api/admin/permissions?type=custom&q=export", headers=h).json()
    assert [p["id"] for p in found] == [pid]
    u = client.patch(f"/api/admin/permissions/{pid}", json={"description": "Export CSV", "enabled": False}, headers=h).json()
    assert u["description"] == "Export CSV" and u["enabled"] is False
    assert client.put(f"/api/admin/roles/viewer/permissions/{pid}", headers=h).json()["changed"] is True
    assert client.delete(f"/api/admin/roles/viewer/permissions/{pid}", headers=h).json()["changed"] is True
    assert client.delete(f"/api/admin/permissions/{pid}", headers=h).json() == {"ok": True}
    assert client.delete(f"/api/admin/permissions/{pid}", headers=h).status_code == 404
    events = [e["event_type"] for e in client.get("/api/admin/audit?prefix=PERMISSION_&limit=50", headers=h).json()]
    for ev in ("PERMISSION_CREATED", "PERMISSION_UPDATED", "PERMISSION_ATTACHED", "PERMISSION_DETACHED", "PERMISSION_DELETED"):
        assert ev in events, ev
    e = client.get("/api/admin/audit?event_type=PERMISSION_ATTACHED&limit=1", headers=h).json()[0]
    assert e["actor_user_id"] == uid(ADMIN) and e["details"]["actor_email"] == ADMIN and e["created_at"]


def test_attach_table_and_persona_take_effect_immediately():
    h, hv = hdr(ADMIN), hdr(VIEWER)  # the viewer's token is issued BEFORE the change and reused after it
    t_orders, p_analyst = perm_id("table:orders"), perm_id("persona:data-analyst")
    assert "orders" not in tables_of(VIEWER)
    assert "data-analyst" not in client.get("/api/auth/me", headers=hv).json()["personas"]
    fake_cat = {"tables": {"orders": {}, "products": {}, "customers": {}}}
    assert set(semantic_layer._visible(fake_cat, guard.resolve(guard.Principal(uid(VIEWER), [])))[0]) == {"products"}
    try:
        assert client.put(f"/api/admin/roles/viewer/permissions/{t_orders}", headers=h).status_code == 200
        assert client.put(f"/api/admin/roles/viewer/permissions/{p_analyst}", headers=h).status_code == 200
        assert "orders" in tables_of(VIEWER)
        assert {t["table"] for t in client.get("/api/tables", headers=hv).json()} >= {"orders", "products"}
        assert set(semantic_layer._visible(fake_cat, guard.resolve(guard.Principal(uid(VIEWER), [])))[0]) == {"orders", "products"}
        assert "data-analyst" in client.get("/api/auth/me", headers=hv).json()["personas"]
        prev = client.get("/api/admin/access/preview?role=viewer", headers=h).json()
        assert "orders" in {t["table"] for t in prev["tables"]} and "data-analyst" in prev["personas"]
    finally:
        client.delete(f"/api/admin/roles/viewer/permissions/{t_orders}", headers=h)
        client.delete(f"/api/admin/roles/viewer/permissions/{p_analyst}", headers=h)
    assert "orders" not in tables_of(VIEWER)
    assert "data-analyst" not in client.get("/api/auth/me", headers=hv).json()["personas"]
    assert client.post("/agent", json={"question": "hi", "persona": "data-analyst"}, headers=hv).status_code == 403


def test_mask_detach_and_disable_unmask_immediately():
    h, analyst = hdr(ADMIN), guard.Principal(uid(ANALYST), [])
    m = perm_id("mask:customers.name")
    name = lambda: guard.call("run_sql", {"sql": "SELECT name FROM customers LIMIT 1"}, analyst)["rows"][0][0]  # noqa: E731
    assert name() == guard.MASK
    try:
        client.delete(f"/api/admin/roles/data_analyst/permissions/{m}", headers=h)
        assert name() != guard.MASK
        client.put(f"/api/admin/roles/data_analyst/permissions/{m}", headers=h)
        assert name() == guard.MASK
        client.patch(f"/api/admin/permissions/{m}", json={"enabled": False}, headers=h)
        assert name() != guard.MASK
    finally:
        client.patch(f"/api/admin/permissions/{m}", json={"enabled": True}, headers=h)
        client.put(f"/api/admin/roles/data_analyst/permissions/{m}", headers=h)
    assert name() == guard.MASK


def test_deny_by_default_for_a_new_role_then_grant_tool_and_table():
    h = hdr(ADMIN)
    assert client.post("/api/admin/roles", json={"name": "Temp Role", "description": "test"}, headers=h).status_code == 201
    email = "temp.perm@example.com"
    assert client.post("/api/auth/register", json={"email": email, "password": "longenough1"}).status_code == 201
    assert client.put(f"/api/admin/users/{uid(email)}/roles", json={"roles": ["temp_role"]}, headers=h).status_code == 200
    me = client.get("/api/auth/me", headers=hdr(email, "longenough1")).json()
    assert me["personas"] == [] and me["roles"] == ["temp_role"]
    prev = client.get(f"/api/admin/access/preview?user={uid(email)}", headers=h).json()
    assert prev["tables"] == [] and prev["tools"] == [] and prev["personas"] == [] and prev["skills"] == []
    p = guard.Principal(uid(email), [])
    token = guard.current_principal.set(p)  # agent path: principal from context -> tool permission is checked
    try:
        assert guard.call("list_tables", {}) == {"error": guard.DENIAL}
        assert guard.call("run_sql", {"sql": "SELECT * FROM products"}, p) == {"error": guard.DENIAL}
        assert personas.get_persona("generalist")["tools"] == []
        for key in ("tool:list_tables", "table:products"):
            client.put(f"/api/admin/roles/temp_role/permissions/{perm_id(key)}", headers=h)
        assert guard.call("list_tables", {})["tables"][0]["table"] == "products"
        assert guard.call("run_sql", {"sql": "SELECT * FROM products"}) == {"error": guard.DENIAL}  # tool not granted
        assert personas.get_persona("generalist")["tools"] == ["list_tables"]
    finally:
        guard.current_principal.reset(token)
