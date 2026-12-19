"""Semantic layer tests. No network: the LLM and embeddings are stubbed, Qdrant is off, the graph is in-memory,
and all artefacts go to a temp dir (data/semantic is never touched)."""
import os
import tempfile
import zlib

_tmp = tempfile.mkdtemp()
for k, v in dict(APP_DB_PATH=os.path.join(_tmp, "app.db"), DEMO_USER_PASSWORD="test-demo-pass-123", GEMINI_API_KEY="",
                 MLFLOW_ENABLED="false", DATA_SCOPE_MODE="on", JWT_SECRET="test-secret-" + "x" * 32).items():
    os.environ.setdefault(k, v)
os.environ.update(SEMANTIC_GRAPH="memory", SEMANTIC_QDRANT="off")

import pytest  # noqa: E402
import yaml  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, embeddings, guard, semantic_layer as sl  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _fake_vec(text):
    v = [0.0] * 128
    for w in sl._tok(text):
        v[zlib.crc32(w.encode()) % 128] += 1.0
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


@pytest.fixture()
def sem(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_GRAPH", "memory")
    monkeypatch.setenv("SEMANTIC_QDRANT", "off")
    monkeypatch.setattr(config, "NEO4J_URI", "")
    monkeypatch.setattr(sl, "SEM_DIR", tmp_path)
    monkeypatch.setattr(embeddings, "available", lambda: False)
    sl.reset()
    yield sl
    sl.reset()


def names(res):
    return [t["table"] for t in res["tables"]]


def test_llm_called_once_then_cached_and_yaml_written(sem, monkeypatch):
    calls = []

    def fake_llm(schema):
        calls.append(1)
        return {"tables": {"shipments": {"description": "LLM: deliveries and SLA.", "synonyms": ["late delivery", "missed sla"]}},
                "relationships": {"orders.customer_id = customers.customer_id": "PLACED"}}

    monkeypatch.setattr(sem, "_llm", fake_llm)
    monkeypatch.setattr(embeddings, "available", lambda: True)
    monkeypatch.setattr(embeddings, "embed_documents", lambda texts: [_fake_vec(t) for t in texts])
    monkeypatch.setattr(embeddings, "embed_query", _fake_vec)
    r = sem.build(use_neo4j=False)
    assert len(calls) == 1 and r["generated_by"].startswith("llm:") and r["vectors"].startswith("embedded 6")
    assert sem.build(use_neo4j=False)["vectors"] == "cached" and len(calls) == 1  # YAML + vectors reused
    cat = sem.load_catalog()
    assert set(cat["tables"]) == {"customers", "products", "orders", "order_items", "shipments", "support_tickets"}
    assert cat["tables"]["order_items"]["concept"] == "OrderLine"
    assert cat["tables"]["shipments"]["description"] == "LLM: deliveries and SLA."
    assert {"from": "Customer", "name": "PLACED", "to": "Order"}.items() <= next(
        x for x in cat["relationships"] if x["child"] == "orders").items()
    assert not any(c["samples"] for c in cat["tables"]["customers"]["columns"] if c["name"] == "name")  # PII never sampled
    res = sem.find_relevant_tables("which deliveries missed SLA")
    assert res["retrieval"] == "hybrid" and names(res)[0] == "shipments"


@pytest.mark.parametrize("q,must,first", [
    ("which deliveries missed SLA", {"shipments", "orders"}, "shipments"),
    ("top customers by revenue", {"customers", "orders", "order_items"}, None),
])
def test_retrieval_examples_keyword_and_graph(sem, q, must, first):
    sem.build(use_neo4j=False)
    res = sem.find_relevant_tables(q)
    assert must <= set(names(res)), res
    if first:
        assert names(res)[0] == first
    if "shipments" in must:
        assert "shipments.order_id = orders.order_id" in res["joins"]
    else:
        assert {"orders.customer_id = customers.customer_id", "order_items.order_id = orders.order_id"} <= set(res["joins"])
        assert any(t["reason"].startswith(("join", "synonym", "keyword", "semantic")) for t in res["tables"])
    assert all("score" in t and t["reason"] for t in res["tables"])


def test_rbac_hides_tables_and_columns(sem):
    sem.build(use_neo4j=False)
    sc = guard.Scope(resolved=True, roles=["x"], tables={"orders": None, "shipments": {"shipment_id", "order_id", "sla_days", "carrier"}},
                     row_filters={"orders": [[]]})
    for q in ("top customers by revenue", "which deliveries missed SLA"):
        res, _ = guard.GUARDED["find_relevant_tables"](sc, question=q)
        assert set(names(res)) <= {"orders", "shipments"}
        cols = {c["name"] for t in res["tables"] for c in t["columns"]} | {c for t in res["tables"] for c in t["other_columns"]}
        assert not cols & {"delivered_date", "transit_business_days", "shipped_date"}
        assert all("customers" not in j for j in res["joins"])
    res, _ = guard.GUARDED["list_tables"](sc, question="late deliveries")  # list_tables(question) delegates
    assert names(res)[0] == "shipments"
    cat = sem.get_catalog(sc)
    assert [t["table"] for t in cat["tables"]] == ["orders", "shipments"]
    orders = cat["tables"][0]
    assert orders["row_count"] is None and not any(c.get("sample_values") for c in orders["columns"])  # row-scoped: no values
    assert sem.get_table_yaml("customers", sc) is None and "delivered_date" not in sem.get_table_yaml("shipments", sc)
    g = sem.get_graph(sc)
    assert g["source"] == "memory" and {n["label"] for n in g["nodes"] if n["type"] == "table"} == {"orders", "shipments"}
    empty = sem.find_relevant_tables("anything", scope=guard.Scope(resolved=True, roles=["none"]))
    assert empty["tables"] == []


def _hdr(email):
    r = client.post("/api/auth/login", json={"email": email, "password": os.environ["DEMO_USER_PASSWORD"]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_yaml_round_trip_and_endpoint_rbac(sem):
    sem.build(use_neo4j=False)
    admin, analyst, viewer = (_hdr(f"{x}@brightline.demo") for x in ("admin", "analyst", "viewer"))
    assert client.get("/api/semantic/catalog").status_code == 401
    text = client.get("/api/semantic/tables/shipments/yaml", headers=admin).text
    doc = yaml.safe_load(text)
    doc["description"] = "EDITED: one row per shipment; late when transit_business_days > sla_days."
    doc["columns"][0]["description"] = "EDITED pk"
    new = yaml.safe_dump(doc, sort_keys=False)
    assert client.put("/api/semantic/tables/shipments/yaml", json={"yaml": new}, headers=analyst).status_code == 403
    bad = yaml.safe_dump({**doc, "columns": [{"name": "no_such_column"}]})
    assert client.put("/api/semantic/tables/shipments/yaml", json={"yaml": bad}, headers=admin).status_code == 400
    assert client.put("/api/semantic/tables/nope/yaml", json={"yaml": "table: nope"}, headers=admin).status_code == 400
    r = client.put("/api/semantic/tables/shipments/yaml", json={"yaml": new}, headers=admin)
    assert r.status_code == 200 and r.json()["saved"]
    sem.build(use_neo4j=False)  # a normal rebuild keeps the human edit
    assert client.get("/api/semantic/tables/shipments/yaml", headers=admin).text == new
    cat = client.get("/api/semantic/catalog", headers=admin).json()
    ship = next(t for t in cat["tables"] if t["table"] == "shipments")
    assert ship["description"].startswith("EDITED") and ship["columns"][0]["description"] == "EDITED pk"
    assert len(cat["ontology"]["relationships"]) == 6
    # viewer only sees products
    assert [t["table"] for t in client.get("/api/semantic/catalog", headers=viewer).json()["tables"]] == ["products"]
    assert client.get("/api/semantic/tables/shipments/yaml", headers=viewer).status_code == 404
    g = client.get("/api/semantic/graph", headers=viewer).json()
    assert {n["label"] for n in g["nodes"] if n["type"] == "table"} == {"products"} and not [e for e in g["edges"] if e["type"] == "fk"]
    res = client.get("/api/semantic/tables", params={"q": "which deliveries missed SLA"}, headers=viewer).json()
    assert set(names(res)) <= {"products"}
    res = client.get("/api/semantic/tables", params={"q": "which deliveries missed SLA"}, headers=analyst).json()
    assert names(res)[0] == "shipments" and all("score" in t and "reason" in t for t in res["tables"])
    masked = next(t for t in client.get("/api/semantic/catalog", headers=analyst).json()["tables"] if t["table"] == "customers")
    assert next(c for c in masked["columns"] if c["name"] == "name")["masked"] is True
    assert client.post("/api/semantic/rebuild", headers=analyst).status_code == 403
