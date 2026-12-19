"""Two access levels: role/feature permissions vs data access. The per-table data policy editor, the admin SQL tester,
the caller's own "My access" view, and the enforcement paths (run_sql, describe_table, list_tables,
find_relevant_tables, semantic catalog/graph/yaml, /api/tables*, the agent's system prompt). No network, no LLM."""
import os
import tempfile

_tmp = tempfile.mkdtemp()
for k, v in dict(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                 MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32,
                 SEMANTIC_GRAPH="memory", SEMANTIC_QDRANT="off").items():
    os.environ.setdefault(k, v)

from fastapi.testclient import TestClient  # noqa: E402

from app import agent, db, guard  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
PW = os.environ["DEMO_USER_PASSWORD"]
ADMIN, VIEWER, EAST = "admin@brightline.demo", "viewer@brightline.demo", "support.east@brightline.demo"
HIDDEN_FOR_VIEWER = ["customers", "orders", "order_items", "shipments", "support_tickets"]


def hdr(email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def policy(role, table, **body):
    r = client.put(f"/api/admin/data-access/{role}/{table}", json=body, headers=hdr(ADMIN))
    assert r.status_code == 200, r.text
    return r.json()


def viewer_paths_text(h) -> str:
    """Everything a viewer can read about tables, concatenated (to check hidden names never appear)."""
    out = [client.get("/api/tables", headers=h).text, client.get("/api/semantic/catalog", headers=h).text,
           client.get("/api/semantic/graph", headers=h).text,
           client.get("/api/semantic/tables", params={"q": "customer tickets orders shipments"}, headers=h).text,
           client.get("/api/tables/products", headers=h).text, client.get("/api/me/access", headers=h).text]
    return "\n".join(out)


def test_data_policy_applies_and_disappears_immediately_for_existing_token():
    hv = hdr(VIEWER)  # token issued BEFORE the grant
    assert client.get("/api/tables/customers", headers=hv).status_code == 404
    out = policy("viewer", "customers", access=True, columns=["customer_id", "name", "region"], masks=["name"],
                 row_filters=[{"column": "region", "values": ["East"]}])
    assert out["access"] and out["granted_columns"] == ["customer_id", "name", "region"] and out["masks"] == ["name"]
    t = client.get("/api/tables/customers", headers=hv).json()
    assert [c["name"] for c in t["columns"]] == ["customer_id", "name", "region"]
    rows = t["rows"]
    assert rows["columns"] == ["customer_id", "name", "region"] and len(rows["rows"]) == 11
    assert all(r[1] == guard.MASK and r[2] == "East" for r in rows["rows"])
    r = guard.call("run_sql", {"sql": "SELECT tier FROM customers"}, guard.Principal(None, ["viewer"]))
    assert "error" in r  # column not granted
    # all columns (table grant) without filter, then revoke everything
    out = policy("viewer", "customers", access=True, columns=[], masks=[], row_filters=[])
    assert out["all_columns"] and "table:customers" in out["added"]
    assert len(client.get("/api/tables/customers", headers=hv).json()["rows"]["rows"]) == 40
    out = policy("viewer", "customers", access=False)
    assert not out["access"] and out["row_filters"] == [] and out["masks"] == []
    assert client.get("/api/tables/customers", headers=hv).status_code == 404
    assert "customers" not in {x["table"] for x in client.get("/api/tables", headers=hv).json()}
    with db.session() as s:
        ev = s.query(db.AuditEvent).filter_by(event_type="DATA_POLICY_SAVED").count()
    assert ev >= 3


def test_data_access_view_and_validation():
    h = hdr(ADMIN)
    d = client.get("/api/admin/data-access", params={"role": "viewer"}, headers=h).json()
    by = {t["table"]: t for t in d["tables"]}
    assert set(by) == set(guard.real_columns()) and by["products"]["all_columns"] and not by["customers"]["access"]
    d = client.get("/api/admin/data-access", params={"role": "support_agent"}, headers=h).json()
    assert {f["column"] for f in {t["table"]: t for t in d["tables"]}["customers"]["row_filters"]} == {"region"}
    bad = client.put("/api/admin/data-access/viewer/customers", json={"access": True, "columns": ["nope"]}, headers=h)
    assert bad.status_code == 400
    assert client.put("/api/admin/data-access/viewer/customers", json={"access": True}, headers=hdr(VIEWER)).status_code == 403


def test_sql_tester_is_admin_only_and_shows_rewrite():
    body = {"user": EAST, "sql": "SELECT o.order_id, c.name, c.region FROM orders o JOIN customers c ON c.customer_id = o.customer_id"}
    assert client.post("/api/admin/access/test-sql", json=body, headers=hdr(VIEWER)).status_code == 403
    r = client.post("/api/admin/access/test-sql", json=body, headers=hdr(ADMIN)).json()
    assert r["allowed"] and "East" in r["rewritten_sql"] and len(r["rows"]) <= 20
    assert all(row[2] == "East" for row in r["rows"])
    r = client.post("/api/admin/access/test-sql", json={**body, "user": VIEWER}, headers=hdr(ADMIN)).json()
    assert not r["allowed"] and r["rewritten_sql"] is None and r["error"] == guard.DENIAL
    assert any("orders" in e for e in r["explanation"]) and any("customers" in e for e in r["explanation"])
    r = client.post("/api/admin/access/test-sql", json={"role": "viewer", "sql": "DELETE FROM products"}, headers=hdr(ADMIN)).json()
    assert not r["allowed"]


def test_my_access_is_own_scope_and_hides_table_names():
    me = client.get("/api/me/access", headers=hdr(VIEWER)).json()
    assert me["user"]["email"] == VIEWER and me["roles"] == ["viewer"] and not me["is_admin"]
    assert [t["table"] for t in me["tables"]] == ["products"] and me["hidden_tables"] == 5
    me = client.get("/api/me/access", headers=hdr(EAST)).json()
    cust = {t["table"]: t for t in me["tables"]}["customers"]
    assert cust["access"] == "filtered" and cust["filters"] == ["Only rows where region = East"]
    assert client.get("/api/me/access").status_code == 401


def test_no_hidden_table_name_on_any_viewer_path():
    text = viewer_paths_text(hdr(VIEWER))
    for t in HIDDEN_FOR_VIEWER:
        assert f'"{t}"' not in text and f"{t}." not in text, t
    p = guard.Principal(None, ["viewer"])
    for name, args in [("run_sql", {"sql": "SELECT * FROM support_tickets"}), ("describe_table", {"table": "orders"}),
                       ("run_sql", {"sql": "SELECT name FROM sqlite_master"}),
                       ("run_sql", {"sql": "SELECT * FROM pragma_table_info('customers')"})]:
        assert guard.call(name, args, p) == {"error": guard.DENIAL} or "error" in guard.call(name, args, p)
    assert client.get("/api/semantic/tables/orders/yaml", headers=hdr(VIEWER)).status_code == 404
    tok = guard.current_principal.set(guard.Principal(None, ["viewer"]))
    try:
        prompt = agent.system_prompt()
    finally:
        guard.current_principal.reset(tok)
    assert "support_tickets" not in prompt and "Operational SQLite database (products)" in prompt
