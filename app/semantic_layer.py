"""Semantic layer over data/demo.db: the agent gets only the tables relevant to a question.

Pipeline (scripts/build_semantic_layer.py or POST /api/semantic/rebuild):
  1. introspect   - columns, types, PK/FK, row counts, <=5 distinct values for small categorical text columns
  2. describe     - ONE Gemini call (JSON) -> table/column descriptions, synonyms, concepts, relationship names;
                    heuristic fallback without an API key. Written to YAML (data/semantic/tables/<t>.yaml +
                    ontology.yaml) only when missing or on --refresh: the YAML is the human-editable source of truth.
  3. compile      - YAML + introspection -> data/semantic/catalog.json (cache, keyed by schema hash)
  4. index        - one embedded doc per table (vectors.json + Qdrant collection `schema_tables`), BM25 at query time
  5. graph        - Neo4j (:BLTable)-[:HAS_COLUMN]->(:BLColumn)-[:REFERENCES]->(:BLColumn), (:BLTable)-[:REPRESENTS]->
                    (:BLConcept)-[:RELATES {name}]->(:BLConcept). Only BL* labels are ever touched. In-memory fallback.

Query: hybrid score (vector + BM25 + synonym phrases) -> top-k over threshold -> shortest FK paths join the picks
-> tables with descriptions, relevant columns and join keys, filtered by the caller's RBAC scope.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import yaml

from . import config, embeddings

SEM_DIR = config.DATA_DIR / "semantic"  # DATA_DIR (default data/)
COLLECTION = "schema_tables"
TOP_K, THRESHOLD, MAX_CATEGORIES = 3, 0.15, 12
_lock = threading.RLock()
_state: dict[str, Any] = {}

# ------------------------------------------------------------------ heuristic defaults (no-LLM fallback)
CONCEPTS = {"customers": "Customer", "products": "Product", "orders": "Order", "order_items": "OrderLine",
            "shipments": "Shipment", "support_tickets": "SupportTicket"}
TABLE_DESC = {
    "customers": "B2B customer accounts with region, tier and join date.",
    "products": "Product catalog: name, category, list unit price and warranty length.",
    "orders": "Order headers: who ordered, when, status and sales region.",
    "order_items": "Order lines: product, quantity, unit price and discount; line revenue = quantity x unit_price less discount.",
    "shipments": "One shipment per order: carrier, ship/delivery dates, SLA days and actual transit business days "
                 "(late when transit_business_days > sla_days).",
    "support_tickets": "Customer support tickets linked to a customer and order: issue type, priority, open/resolve dates.",
}
SYNONYMS = {
    "customers": ["client", "account", "buyer", "top customers", "customer tier", "customer region"],
    "products": ["item", "sku", "catalog", "product category", "warranty", "list price"],
    "orders": ["purchase", "order status", "order date", "sales order", "order volume"],
    "order_items": ["order line", "line item", "revenue", "sales", "quantity sold", "discount", "spend"],
    "shipments": ["delivery", "late delivery", "missed sla", "on time", "carrier", "shipping", "transit time"],
    "support_tickets": ["ticket", "complaint", "issue", "support case", "escalation", "priority", "resolution time"],
}
REL_NAMES = {("customers", "orders"): "PLACED", ("orders", "order_items"): "CONTAINS", ("products", "order_items"): "ORDERED_IN",
             ("orders", "shipments"): "FULFILLED_BY", ("orders", "support_tickets"): "HAS_TICKET",
             ("customers", "support_tickets"): "RAISED"}
PII_NAMES = {"email", "phone", "address", "notes", "contact_name"}
STOP = {"the", "a", "an", "of", "by", "for", "which", "what", "who", "is", "are", "was", "were", "to", "in", "on", "and",
        "or", "with", "me", "show", "list", "how", "many", "much", "per", "each", "all", "did", "do", "does", "their", "our",
        "from", "that", "this", "have", "has", "it", "be", "give", "find", "get"}


def _camel(t: str) -> str:
    parts = t.split("_")
    parts[-1] = _stem(parts[-1])
    return "".join(p.capitalize() for p in parts)


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _tok(s: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", str(s).lower().replace("_", " ")) if w not in STOP]


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _is_pii(table: str, col: str) -> bool:
    return col in PII_NAMES or (col == "name" and table == "customers")


# ------------------------------------------------------------------ 1. introspection
def introspect(db_path: Path | None = None) -> dict:
    con = sqlite3.connect(f"file:{Path(db_path or config.DB_PATH).as_posix()}?mode=ro", uri=True)
    out: dict[str, dict] = {}
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for t in names:
            cols = [{"name": r[1], "type": r[2] or "", "pk": bool(r[5]), "references": None} for r in con.execute(f'PRAGMA table_info("{t}")')]
            for r in con.execute(f'PRAGMA foreign_key_list("{t}")'):
                for c in cols:
                    if c["name"] == r[3]:
                        c["references"] = f"{r[2]}.{r[4] or r[3]}"
            for c in cols:  # a few distinct values for small categorical text columns only (never PII, never bulk)
                c["samples"] = []
                if not _is_pii(t, c["name"]) and any(x in c["type"].upper() for x in ("CHAR", "TEXT")):
                    q = f'"{c["name"]}"'
                    if con.execute(f'SELECT COUNT(DISTINCT {q}) FROM "{t}"').fetchone()[0] <= MAX_CATEGORIES:
                        c["samples"] = [r[0] for r in con.execute(
                            f'SELECT DISTINCT {q} FROM "{t}" WHERE {q} IS NOT NULL AND length({q}) <= 40 ORDER BY 1 LIMIT 5')]
            out[t] = {"rows": con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0], "columns": cols}
    finally:
        con.close()
    pks = {c["name"]: t for t, v in out.items() for c in v["columns"] if c["pk"]}  # infer FKs when none are declared
    for t, v in out.items():
        for c in v["columns"]:
            if not c["references"] and not c["pk"] and pks.get(c["name"], t) != t:
                c["references"] = f"{pks[c['name']]}.{c['name']}"
    return out


def schema_hash(schema: dict) -> str:
    return _sha({t: [(c["name"], c["type"], c["pk"], c["references"]) for c in v["columns"]] for t, v in schema.items()})


def _fks(schema: dict) -> list[dict]:
    out = []
    for t, v in schema.items():
        for c in v["columns"]:
            if c["references"]:
                pt, pc = c["references"].split(".", 1)
                if pt in schema:
                    out.append({"child": t, "child_col": c["name"], "parent": pt, "parent_col": pc,
                                "join": f"{t}.{c['name']} = {pt}.{pc}"})
    return out


# ------------------------------------------------------------------ 2. descriptions (heuristic + one LLM call)
def _col_desc(t: str, c: dict) -> str:
    if c["pk"]:
        return f"Primary key of {t}."
    if c["references"]:
        return f"Foreign key to {c['references']}."
    return c["name"].replace("_", " ").capitalize() + "."


def _heuristic(schema: dict) -> dict:
    tables = {}
    for t, v in schema.items():
        concept = CONCEPTS.get(t) or _camel(t)
        tables[t] = {"concept": concept, "description": TABLE_DESC.get(t, f"{concept} records."), "synonyms": SYNONYMS.get(t, []),
                     "columns": {c["name"]: {"description": _col_desc(t, c), "pii": _is_pii(t, c["name"])} for c in v["columns"]}}
    rels = {f["join"]: REL_NAMES.get((f["parent"], f["child"]), f"HAS_{_camel(f['child']).upper()}") for f in _fks(schema)}
    return {"tables": tables, "relationships": rels, "concepts": {}, "generated_by": "heuristic"}


def _llm(schema: dict) -> dict:
    from google.genai import types

    brief = {t: [{k: c[k] for k in ("name", "type", "pk", "references", "samples")} for c in v["columns"]] for t, v in schema.items()}
    prompt = f"""You document a SQLite database for a text-to-SQL agent. Brightline Supplies is a B2B office-supplies company.
Tables and columns (with a few sample values): {json.dumps(brief)}
Foreign keys: {json.dumps([f["join"] for f in _fks(schema)])}
Suggested concepts: {json.dumps(CONCEPTS)}
Return ONLY JSON of this shape:
{{"tables": {{"<table>": {{"description": "1-2 sentences, mention how business metrics are computed",
  "concept": "singular CamelCase business concept", "synonyms": ["5-10 short business phrases users say, e.g. late delivery"],
  "columns": {{"<column>": {{"description": "short", "pii": false}}}}}}}},
 "concepts": {{"<Concept>": "one sentence"}},
 "relationships": {{"<foreign key string exactly as given>": "UPPER_SNAKE verb read as <parent concept> VERB <child concept>, e.g. PLACED"}}}}"""
    res = embeddings.client().models.generate_content(
        model=config.CHAT_MODEL, contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.1))
    return json.loads(res.text)


def _merge(base: dict, llm: dict) -> dict:
    for t, b in base["tables"].items():
        lt = (llm.get("tables") or {}).get(t) or {}
        for k in ("description", "concept"):
            if isinstance(lt.get(k), str) and lt[k].strip():
                b[k] = lt[k].strip()
        if isinstance(lt.get("synonyms"), list) and lt["synonyms"]:
            b["synonyms"] = list(dict.fromkeys([str(s).lower() for s in lt["synonyms"]] + b["synonyms"]))[:14]
        for c, lc in (lt.get("columns") or {}).items():
            if c in b["columns"] and isinstance(lc, dict):
                if isinstance(lc.get("description"), str) and lc["description"].strip():
                    b["columns"][c]["description"] = lc["description"].strip()
                b["columns"][c]["pii"] = bool(lc.get("pii")) or b["columns"][c]["pii"]
    for j, n in (llm.get("relationships") or {}).items():
        if j in base["relationships"] and isinstance(n, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,40}", n.strip()):
            base["relationships"][j] = n.strip()
    base["concepts"] = {k: v for k, v in (llm.get("concepts") or {}).items() if isinstance(v, str)}
    return base


def _tables_dir() -> Path:
    return SEM_DIR / "tables"


def _write_yaml(schema: dict, gen: dict, only_missing: bool) -> list[str]:
    d = _tables_dir()
    d.mkdir(parents=True, exist_ok=True)
    fks, written = _fks(schema), []
    concept = {t: gen["tables"][t]["concept"] for t in schema}
    for t, v in schema.items():
        path = d / f"{t}.yaml"
        if only_missing and path.exists():
            continue
        g = gen["tables"][t]
        rels = [{"name": gen["relationships"][f["join"]], "to_table": f["child"], "join": f["join"], "cardinality": "one-to-many"}
                for f in fks if f["parent"] == t]
        rels += [{"name": gen["relationships"][f["join"]], "to_table": f["parent"], "join": f["join"], "cardinality": "many-to-one"}
                 for f in fks if f["child"] == t]
        doc = {"table": t, "concept": g["concept"], "description": g["description"], "synonyms": g["synonyms"],
               "row_count": v["rows"], "primary_key": [c["name"] for c in v["columns"] if c["pk"]],
               "columns": [{"name": c["name"], "type": c["type"], "description": g["columns"][c["name"]]["description"],
                            "sample_values": [] if g["columns"][c["name"]]["pii"] else c["samples"],
                            "pii": g["columns"][c["name"]]["pii"]} for c in v["columns"]],
               "relationships": rels}
        path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
        written.append(t)
    op = SEM_DIR / "ontology.yaml"
    if not (only_missing and op.exists()):
        onto = {"generated_by": gen["generated_by"],
                "concepts": [{"name": concept[t], "table": t, "description": gen["concepts"].get(concept[t]) or gen["tables"][t]["description"]}
                             for t in schema],
                "relationships": [{"name": gen["relationships"][f["join"]], "from": concept[f["parent"]], "to": concept[f["child"]],
                                   "join": f["join"], "cardinality": "one-to-many"} for f in fks]}
        op.write_text(yaml.safe_dump(onto, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
        written.append("ontology")
    return written


# ------------------------------------------------------------------ 3. compile YAML -> catalog.json
def _load_yaml(path: Path) -> dict:
    try:
        d = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        return d if isinstance(d, dict) else {}
    except yaml.YAMLError:
        return {}


def compile_catalog(schema: dict) -> dict:
    gen = _heuristic(schema)  # fills anything the YAML lacks (e.g. a new column)
    onto = _load_yaml(SEM_DIR / "ontology.yaml")
    rel_names = {r["join"]: r["name"] for r in onto.get("relationships") or [] if isinstance(r, dict) and r.get("join") and r.get("name")}
    concept_desc = {c["name"]: c.get("description", "") for c in onto.get("concepts") or [] if isinstance(c, dict) and c.get("name")}
    tables = {}
    for t, v in schema.items():
        y, g = _load_yaml(_tables_dir() / f"{t}.yaml"), gen["tables"][t]
        ycols = {c.get("name"): c for c in y.get("columns") or [] if isinstance(c, dict)}
        cols = []
        for c in v["columns"]:
            yc = ycols.get(c["name"], {})
            pii = bool(yc.get("pii", g["columns"][c["name"]]["pii"]))
            cols.append({**{k: c[k] for k in ("name", "type", "pk", "references")},
                         "description": str(yc.get("description") or g["columns"][c["name"]]["description"]),
                         "pii": pii, "samples": [] if pii else c["samples"]})
        tables[t] = {"table": t, "concept": str(y.get("concept") or g["concept"]),
                     "description": str(y.get("description") or g["description"]),
                     "synonyms": [str(s) for s in (y.get("synonyms") or g["synonyms"])],
                     "rows": v["rows"], "primary_key": [c["name"] for c in v["columns"] if c["pk"]], "columns": cols}
    rels = [{**f, "name": rel_names.get(f["join"]) or gen["relationships"][f["join"]],
             "from": tables[f["parent"]]["concept"], "to": tables[f["child"]]["concept"]} for f in _fks(schema)]
    concepts = {tb["concept"]: concept_desc.get(tb["concept"]) or tb["description"] for tb in tables.values()}
    return {"schema_hash": schema_hash(schema), "generated_by": onto.get("generated_by", "heuristic"),
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "tables": tables, "relationships": rels, "concepts": concepts}


def table_doc(tb: dict, rels: list[dict] | None = None) -> str:
    cols = "; ".join(f"{c['name']} ({c['type']}): {c['description']}" for c in tb["columns"])
    r = "; ".join(f"{x['from']} {x['name']} {x['to']}" for x in rels or [] if tb["table"] in (x["child"], x["parent"]))
    return (f"Table {tb['table']} (concept {tb['concept']}). {tb['description']} Synonyms: {', '.join(tb['synonyms'])}. "
            f"Columns: {cols}. Relationships: {r}")


# ------------------------------------------------------------------ 4. vector index (vectors.json + Qdrant)
def _index(cat: dict, embed: bool = True) -> tuple[str, str]:
    vp = SEM_DIR / "vectors.json"
    old = json.loads(vp.read_text(encoding="utf-8")) if vp.exists() else {}
    vecs, todo = {}, []
    for t, tb in cat["tables"].items():
        text = table_doc(tb, cat["relationships"])
        h = _sha([text, config.EMBED_MODEL])
        if old.get(t, {}).get("hash") == h:
            vecs[t] = old[t]
        else:
            todo.append((t, text, h))
    status = "cached"
    if todo:
        if embed and embeddings.available():
            try:
                for (t, _, h), v in zip(todo, embeddings.embed_documents([x[1] for x in todo])):
                    vecs[t] = {"hash": h, "vector": v}
                status = f"embedded {len(todo)} table(s)"
            except Exception as e:
                status = f"embedding failed ({type(e).__name__}); keyword-only for {len(todo)} table(s)"
        else:
            status = f"no embeddings for {len(todo)} table(s); keyword-only"
    vp.write_text(json.dumps(vecs), encoding="utf-8")
    _state.pop("vec_mtime", None)
    return status, _sync_qdrant(vecs)


def _sync_qdrant(vecs: dict) -> str:
    if os.getenv("SEMANTIC_QDRANT", "on").strip().lower() == "off" or not vecs:
        return "skipped"
    sig = _sha(sorted((t, v["hash"]) for t, v in vecs.items()))[:16]
    if _state.get("qdrant_sig") == sig:
        return "ok"
    try:
        from qdrant_client.models import Distance, PointStruct, VectorParams

        from . import retrieval

        q, names = retrieval.get_qdrant(), sorted(vecs)
        if q.collection_exists(COLLECTION):
            pts = q.retrieve(COLLECTION, ids=[0], with_payload=True)
            if pts and pts[0].payload.get("sig") == sig and q.count(COLLECTION).count == len(names):
                _state["qdrant_sig"] = sig
                return "ok"
            q.delete_collection(COLLECTION)  # our own collection only; the docs collection is never touched
        q.create_collection(COLLECTION, vectors_config=VectorParams(size=len(vecs[names[0]]["vector"]), distance=Distance.COSINE))
        q.upsert(COLLECTION, points=[PointStruct(id=i, vector=vecs[t]["vector"], payload={"table": t, "sig": sig}) for i, t in enumerate(names)])
        _state["qdrant_sig"] = sig
        return "ok"
    except Exception as e:  # e.g. local Qdrant folder locked by another process -> vectors.json is used instead
        return f"unavailable ({type(e).__name__})"


# ------------------------------------------------------------------ 5. graph (Neo4j, BL* labels only; in-memory fallback)
def _neo4j():
    if os.getenv("SEMANTIC_GRAPH", "auto").strip().lower() == "memory" or not config.NEO4J_URI:
        return None
    if time.time() - _state.get("neo4j_failed_at", 0) < 300:
        return None
    if "neo4j" not in _state:
        try:
            from neo4j import GraphDatabase, TrustCustomCAs

            uri, extra = config.NEO4J_URI, {}
            if "+s://" in uri and os.getenv("NEO4J_TRUST", "certifi").strip().lower() == "certifi":
                import certifi  # Mozilla CA bundle: the Windows store may not verify Aura's chain from Python

                uri, extra = uri.replace("+s://", "://", 1), {"encrypted": True, "trusted_certificates": TrustCustomCAs(certifi.where())}
            d = GraphDatabase.driver(uri, auth=(config.NEO4J_USERNAME, config.NEO4J_PASSWORD), connection_timeout=8,
                                     max_transaction_retry_time=5, **extra)
            d.verify_connectivity()
            _state["neo4j"] = d
        except Exception as e:
            _state["neo4j_failed_at"], _state["neo4j_error"] = time.time(), type(e).__name__
            return None
    return _state["neo4j"]


def _cypher(query: str, **params) -> list:
    d = _neo4j()
    if d is None:
        raise RuntimeError("neo4j unavailable")
    try:
        return d.execute_query(query, parameters_=params, database_=config.NEO4J_DATABASE or None).records
    except Exception as e:
        _state.pop("neo4j", None)
        _state["neo4j_failed_at"], _state["neo4j_error"] = time.time(), type(e).__name__
        raise


def sync_neo4j(cat: dict) -> dict | str:
    d = _neo4j()
    if d is None:
        return f"skipped ({_state.get('neo4j_error', 'not configured or disabled')})"
    tables = [{"name": t, "description": tb["description"], "rows": tb["rows"], "concept": tb["concept"],
               "concept_desc": cat["concepts"].get(tb["concept"], "")} for t, tb in cat["tables"].items()]
    cols = [{"table": t, "fqn": f"{t}.{c['name']}", "name": c["name"], "type": c["type"], "pk": c["pk"], "pii": c["pii"],
             "description": c["description"]} for t, tb in cat["tables"].items() for c in tb["columns"]]
    fks = [{"src": f"{r['child']}.{r['child_col']}", "dst": f"{r['parent']}.{r['parent_col']}"} for r in cat["relationships"]]
    rels = [{"src": r["from"], "dst": r["to"], "name": r["name"], "join": r["join"]} for r in cat["relationships"]]

    def work(tx):  # one transaction: readers never see a half-built graph. Only BL* labels are matched or deleted.
        for label in ("BLColumn", "BLTable", "BLConcept"):
            tx.run(f"MATCH (n:{label}) DETACH DELETE n")
        tx.run("UNWIND $rows AS r MERGE (t:BLTable {name: r.name}) SET t.description = r.description, t.rows = r.rows "
               "MERGE (k:BLConcept {name: r.concept}) SET k.description = r.concept_desc MERGE (t)-[:REPRESENTS]->(k)", rows=tables)
        tx.run("UNWIND $rows AS r MATCH (t:BLTable {name: r.table}) MERGE (c:BLColumn {fqn: r.fqn}) "
               "SET c.name = r.name, c.table = r.table, c.type = r.type, c.pk = r.pk, c.pii = r.pii, c.description = r.description "
               "MERGE (t)-[:HAS_COLUMN]->(c)", rows=cols)
        tx.run("UNWIND $rows AS r MATCH (a:BLColumn {fqn: r.src}), (b:BLColumn {fqn: r.dst}) MERGE (a)-[:REFERENCES]->(b)", rows=fks)
        tx.run("UNWIND $rows AS r MATCH (a:BLConcept {name: r.src}), (b:BLConcept {name: r.dst}) "
               "MERGE (a)-[x:RELATES {name: r.name}]->(b) SET x.join = r.join", rows=rels)

    try:
        with d.session(database=config.NEO4J_DATABASE or None) as s:
            s.execute_write(work)
        counts = {}
        for key, q in [("BLTable", "MATCH (n:BLTable) RETURN count(n) AS c"), ("BLColumn", "MATCH (n:BLColumn) RETURN count(n) AS c"),
                       ("BLConcept", "MATCH (n:BLConcept) RETURN count(n) AS c"),
                       ("HAS_COLUMN", "MATCH (:BLTable)-[r:HAS_COLUMN]->(:BLColumn) RETURN count(r) AS c"),
                       ("REFERENCES", "MATCH (:BLColumn)-[r:REFERENCES]->(:BLColumn) RETURN count(r) AS c"),
                       ("REPRESENTS", "MATCH (:BLTable)-[r:REPRESENTS]->(:BLConcept) RETURN count(r) AS c"),
                       ("RELATES", "MATCH (:BLConcept)-[r:RELATES]->(:BLConcept) RETURN count(r) AS c")]:
            counts[key] = _cypher(q)[0]["c"]
        return counts
    except Exception as e:
        return f"failed ({type(e).__name__})"


# ------------------------------------------------------------------ build / load
def build(refresh: bool = False, use_llm: bool = True, use_neo4j: bool = True, embed: bool = True) -> dict:
    with _lock:
        SEM_DIR.mkdir(parents=True, exist_ok=True)
        schema = introspect()
        h = schema_hash(schema)
        report: dict[str, Any] = {"schema_hash": h[:12], "tables": len(schema)}
        missing = not (SEM_DIR / "ontology.yaml").exists() or any(not (_tables_dir() / f"{t}.yaml").exists() for t in schema)
        if refresh or missing:
            gen = _heuristic(schema)
            if use_llm and embeddings.available():
                try:
                    gen = _merge(gen, _llm(schema))
                    gen["generated_by"] = f"llm:{config.CHAT_MODEL}"
                except Exception as e:
                    report["llm_error"] = type(e).__name__
            report["yaml"] = f"wrote {_write_yaml(schema, gen, only_missing=not refresh)} ({gen['generated_by']})"
        else:
            report["yaml"] = "kept (human-editable; pass --refresh to regenerate)"
        old = json.loads((SEM_DIR / "catalog.json").read_text(encoding="utf-8")) if (SEM_DIR / "catalog.json").exists() else {}
        if old and old.get("schema_hash") != h:
            report["schema_changed"] = "new columns use heuristic descriptions until edited or --refresh"
        cat = compile_catalog(schema)
        (SEM_DIR / "catalog.json").write_text(json.dumps(cat, indent=1), encoding="utf-8")
        _state.pop("cat_mtime", None)
        report["generated_by"] = cat["generated_by"]
        report["vectors"], report["qdrant"] = _index(cat, embed)
        report["neo4j"] = sync_neo4j(cat) if use_neo4j else "skipped (--no-neo4j)"
        return report


def reset() -> None:
    with _lock:
        d = _state.pop("neo4j", None)
        if d is not None:
            d.close()
        _state.clear()


def load_catalog() -> dict:
    p = SEM_DIR / "catalog.json"
    with _lock:
        if not p.exists():  # first use without a build: heuristic catalog, no LLM/embedding/Neo4j calls
            build(use_llm=False, use_neo4j=False, embed=False)
        m = p.stat().st_mtime_ns
        if _state.get("cat_mtime") != m:
            _state["cat"], _state["cat_mtime"] = json.loads(p.read_text(encoding="utf-8")), m
        return _state["cat"]


def _vectors() -> dict:
    p = SEM_DIR / "vectors.json"
    if not p.exists():
        return {}
    m = p.stat().st_mtime_ns
    if _state.get("vec_mtime") != m:
        _state["vecs"], _state["vec_mtime"] = json.loads(p.read_text(encoding="utf-8")), m
    return _state["vecs"]


# ------------------------------------------------------------------ RBAC views (scope = guard.Scope; None = unrestricted)
def _visible(cat: dict, scope) -> tuple[dict, dict, set, bool]:
    if scope is None or getattr(scope, "is_admin", False):
        return {t: None for t in cat["tables"]}, {}, set(), True
    vis = {t: scope.tables[t] for t in cat["tables"] if t in (scope.tables or {})}
    return vis, scope.masks or {}, set(scope.row_filters or {}), False


def _col_ok(vis: dict, t: str, c: str) -> bool:
    return t in vis and (vis[t] is None or c in vis[t])


def _rel_ok(vis: dict, r: dict) -> bool:
    return _col_ok(vis, r["child"], r["child_col"]) and _col_ok(vis, r["parent"], r["parent_col"])


def _col_view(t: str, c: dict, vis: dict, masks: dict, scoped: set, admin: bool, full: bool = False) -> dict:
    d = {"name": c["name"], "type": c["type"], "description": c["description"]}
    if c["pk"]:
        d["pk"] = True
    if c["references"] and _col_ok(vis, *c["references"].split(".", 1)):
        d["references"] = c["references"]
    if c["samples"] and (admin or (t not in scoped and c["name"] not in masks.get(t, set()))):
        d["sample_values"] = c["samples"]  # row-scoped / masked users never see cross-scope values
    if full:
        d["pii"] = c["pii"]
        d["masked"] = c["name"] in masks.get(t, set())
    return d


def _table_view(cat: dict, t: str, vis: dict, masks: dict, scoped: set, admin: bool) -> dict:
    tb = cat["tables"][t]
    rels = []
    for r in cat["relationships"]:
        if t in (r["child"], r["parent"]) and _rel_ok(vis, r):
            other = r["parent"] if r["child"] == t else r["child"]
            rels.append({"name": r["name"], "to_table": other, "join": r["join"],
                         "cardinality": "many-to-one" if r["child"] == t else "one-to-many"})
    return {"table": t, "concept": tb["concept"], "description": tb["description"], "synonyms": tb["synonyms"],
            "row_count": tb["rows"] if admin or t not in scoped else None, "primary_key": tb["primary_key"],
            "columns": [_col_view(t, c, vis, masks, scoped, admin, True) for c in tb["columns"] if _col_ok(vis, t, c["name"])],
            "relationships": rels}


# ------------------------------------------------------------------ retrieval
def _lexical(question: str, docs: dict[str, str], synonyms: dict[str, list[str]]) -> tuple[dict, dict]:
    from rank_bm25 import BM25Okapi

    qt = _tok(question)
    names = list(docs)
    raw = BM25Okapi([_tok(docs[t]) for t in names]).get_scores(qt) if qt else [0.0] * len(names)
    top = max(max(raw), 1e-9)
    qtext = f" {' '.join(qt)} "
    scores, hits = {}, {}
    for t, s in zip(names, raw):
        phrases = [syn for syn in synonyms[t] if _tok(syn) and f" {' '.join(_tok(syn))} " in qtext]
        phrases += [t] if " ".join(_tok(t)) and f" {' '.join(_tok(t))} " in qtext and t not in phrases else []
        phrases = list({" ".join(_tok(p)): p for p in phrases}.values())  # "delivery" == "deliveries"
        bonus = min(0.6, sum(0.25 * len(_tok(p)) for p in phrases))
        scores[t], hits[t] = 0.6 * max(s, 0) / top + bonus, phrases
    return scores, hits


def _vector_scores(question: str, names: list[str]) -> dict:
    vecs = {t: v for t, v in _vectors().items() if t in names}
    if not vecs or not embeddings.available():
        return {}
    try:
        qv = embeddings.embed_query(question)
    except Exception:
        return {}
    raw = None
    if _sync_qdrant(_vectors()) == "ok":
        try:
            from . import retrieval

            res = retrieval.get_qdrant().query_points(COLLECTION, query=qv, limit=len(_vectors()), with_payload=True)
            raw = {p.payload["table"]: float(p.score) for p in res.points if p.payload["table"] in vecs}
        except Exception:
            raw = None
    if raw is None:
        raw = {t: sum(a * b for a, b in zip(qv, v["vector"])) for t, v in vecs.items()}
    lo, hi = min(raw.values()), max(raw.values())
    return {t: (s - lo) / (hi - lo) if hi > lo else 0.5 for t, s in raw.items()}  # cosine spread is narrow: min-max


def _memory_path(start: str, tree: set, edges: list[dict]) -> list[dict]:
    adj: dict[str, list[tuple[str, dict]]] = {}
    for r in edges:
        adj.setdefault(r["child"], []).append((r["parent"], r))
        adj.setdefault(r["parent"], []).append((r["child"], r))
    prev: dict[str, tuple[str, dict] | None] = {start: None}
    dq = deque([start])
    while dq:
        n = dq.popleft()
        if n in tree:
            path = []
            while prev[n]:
                n, r = prev[n][0], prev[n][1]
                path.append(r)
            return path
        for m, r in adj.get(n, []):
            if m not in prev:
                prev[m] = (n, r)
                dq.append(m)
    return []


def _neo4j_path(start: str, tree: set, vis_tables: list, vis_cols: list, by_join: dict) -> list[dict]:
    recs = _cypher(
        "MATCH (b:BLTable {name: $start}), (a:BLTable) WHERE a.name IN $tree "
        "MATCH p = shortestPath((b)-[:HAS_COLUMN|REFERENCES*..12]-(a)) "
        "WHERE all(n IN nodes(p) WHERE (n:BLTable AND n.name IN $tables) OR (n:BLColumn AND n.fqn IN $cols)) "
        "RETURN [r IN relationships(p) WHERE type(r) = 'REFERENCES' | [startNode(r).fqn, endNode(r).fqn]] AS refs "
        "ORDER BY length(p) LIMIT 1", start=start, tree=sorted(tree), tables=vis_tables, cols=vis_cols)
    return [by_join[f"{s} = {e}"] for s, e in recs[0]["refs"] if f"{s} = {e}" in by_join] if recs else []


def find_relevant_tables(question: str, k: int = TOP_K, scope=None) -> dict:
    cat = load_catalog()
    vis, masks, scoped, admin = _visible(cat, scope)
    if not vis:
        return {"question": question, "tables": [], "joins": [], "note": "No tables are visible for your access level."}
    names = sorted(vis)
    vtab = {t: {**cat["tables"][t], "columns": [c for c in cat["tables"][t]["columns"] if _col_ok(vis, t, c["name"])]} for t in names}
    edges = [r for r in cat["relationships"] if _rel_ok(vis, r)]
    lex, hits = _lexical(question, {t: table_doc(vtab[t], edges) for t in names}, {t: vtab[t]["synonyms"] for t in names})
    vec = _vector_scores(question, names)
    score = {t: round(float(0.5 * vec[t] + 0.5 * lex[t] if t in vec else lex[t]), 3) for t in names}
    best = max(score.values())
    picked = [t for t in sorted(names, key=lambda x: -score[x]) if score[t] > 0 and score[t] >= max(THRESHOLD, 0.4 * best)][: max(1, min(int(k or TOP_K), 6))]

    reasons: dict[str, str] = {}
    for t in picked:
        parts = (["semantic match"] if vec.get(t, 0) >= 0.5 else []) + ([f"synonym match: {', '.join(hits[t])}"] if hits[t] else [])
        reasons[t] = " + ".join(parts) or "keyword match"
    by_join = {r["join"]: r for r in edges}
    graph, used = "memory", []
    tree = set(picked[:1])
    for t in picked[1:]:
        path = None
        if _neo4j() is not None:
            try:
                path = _neo4j_path(t, tree, names, [f"{x}.{c['name']}" for x in names for c in vtab[x]["columns"]], by_join)
                graph = "neo4j"
            except Exception:
                path = None
        if path is None:
            path = _memory_path(t, tree, edges)
        for r in path:
            used.append(r)
            for x in (r["child"], r["parent"]):
                if x not in tree and x not in picked:
                    reasons.setdefault(x, f"join path ({picked[0]} <-> {t})")
                tree.add(x)
        tree.add(t)
    if len(picked) == 1:  # single table: add the tables it references (dimension context for filters/grouping)
        for r in edges:
            if r["child"] == picked[0]:
                used.append(r)
                reasons.setdefault(r["parent"], f"join context (referenced by {picked[0]})")
    order = picked + [t for t in reasons if t not in picked]
    used = list({r["join"]: r for r in used}.values())

    qt = set(_tok(question))
    out = []
    for t in order:
        keys = {c["name"] for c in vtab[t]["columns"] if c["pk"]} | {r["child_col"] for r in used if r["child"] == t} | \
               {r["parent_col"] for r in used if r["parent"] == t}
        rel = [c for c in vtab[t]["columns"] if c["name"] in keys or qt & set(_tok(c["name"] + " " + c["description"]))]
        out.append({"table": t, "concept": vtab[t]["concept"], "description": vtab[t]["description"],
                    "score": score[t], "reason": reasons[t],
                    "columns": [_col_view(t, c, vis, masks, scoped, admin) for c in rel],
                    "other_columns": [c["name"] for c in vtab[t]["columns"] if c not in rel]})
    return {"question": question, "tables": out, "joins": [r["join"] for r in used],
            "relationships": [f"{r['from']} {r['name']} {r['to']}" for r in used],
            "retrieval": "hybrid" if vec else "keyword", "graph": graph}


# ------------------------------------------------------------------ catalog / graph / YAML APIs
def get_catalog(scope=None) -> dict:
    cat = load_catalog()
    vis, masks, scoped, admin = _visible(cat, scope)
    concepts = {cat["tables"][t]["concept"] for t in vis}
    rels = [r for r in cat["relationships"] if _rel_ok(vis, r)]
    return {"schema_hash": cat["schema_hash"][:12], "generated_by": cat["generated_by"], "built_at": cat["built_at"],
            "tables": [_table_view(cat, t, vis, masks, scoped, admin) for t in sorted(vis)],
            "ontology": {"concepts": [{"name": c, "description": cat["concepts"].get(c, ""),
                                       "tables": sorted(t for t in vis if cat["tables"][t]["concept"] == c)} for c in sorted(concepts)],
                         "relationships": [{"name": r["name"], "from": r["from"], "to": r["to"], "join": r["join"],
                                            "cardinality": "one-to-many"} for r in rels]}}


def get_graph(scope=None) -> dict:
    cat = load_catalog()
    vis, *_ = _visible(cat, scope)
    source = "memory"
    tables = [(t, tb["description"], tb["concept"], tb["rows"]) for t, tb in cat["tables"].items()]
    fks = [(r["child"], r["child_col"], r["parent"], r["parent_col"]) for r in cat["relationships"]]
    rels = [(r["from"], r["name"], r["to"], r["join"]) for r in cat["relationships"]]
    if _neo4j() is not None:
        try:
            tables = [(r["t"], r["d"], r["k"], r["n"]) for r in _cypher(
                "MATCH (t:BLTable) OPTIONAL MATCH (t)-[:REPRESENTS]->(k:BLConcept) RETURN t.name AS t, t.description AS d, k.name AS k, t.rows AS n")]
            fks = [(r["a"], r["ac"], r["b"], r["bc"]) for r in _cypher(
                "MATCH (a:BLTable)-[:HAS_COLUMN]->(x:BLColumn)-[:REFERENCES]->(y:BLColumn)<-[:HAS_COLUMN]-(b:BLTable) "
                "RETURN a.name AS a, x.name AS ac, b.name AS b, y.name AS bc")]
            rels = [(r["x"], r["n"], r["y"], r["j"]) for r in _cypher(
                "MATCH (x:BLConcept)-[r:RELATES]->(y:BLConcept) RETURN x.name AS x, r.name AS n, y.name AS y, r.join AS j")]
            source = "neo4j"
        except Exception:
            source = "memory"
    nodes, edges, concepts = [], [], set()
    for t, d, k, n in tables:
        if t not in vis:
            continue
        nodes.append({"id": f"table:{t}", "type": "table", "label": t, "description": d, "concept": k})
        if k:
            concepts.add(k)
            edges.append({"id": f"represents:{t}", "source": f"table:{t}", "target": f"concept:{k}", "type": "represents", "label": "REPRESENTS"})
    nodes += [{"id": f"concept:{k}", "type": "concept", "label": k, "description": cat["concepts"].get(k, "")} for k in sorted(concepts)]
    ok_joins = set()
    for a, ac, b, bc in fks:
        if _col_ok(vis, a, ac) and _col_ok(vis, b, bc):
            j = f"{a}.{ac} = {b}.{bc}"
            ok_joins.add(j)
            edges.append({"id": f"fk:{a}.{ac}", "source": f"table:{a}", "target": f"table:{b}", "type": "fk", "label": j})
    for x, n, y, j in rels:
        if x in concepts and y in concepts and j in ok_joins:
            edges.append({"id": f"relates:{j}", "source": f"concept:{x}", "target": f"concept:{y}", "type": "relates", "label": n, "join": j})
    return {"source": source, "nodes": nodes, "edges": edges}


def get_table_yaml(table: str, scope=None) -> str | None:
    """Admins get the raw file; everyone else a YAML rendering of what their scope allows (None = not visible)."""
    cat = load_catalog()
    vis, masks, scoped, admin = _visible(cat, scope)
    if table not in vis:
        return None
    path = _tables_dir() / f"{table}.yaml"
    if admin and path.exists():
        return path.read_text(encoding="utf-8")
    v = _table_view(cat, table, vis, masks, scoped, admin)
    for c in v["columns"]:
        c.pop("masked", None)
        c.setdefault("sample_values", [])
    return yaml.safe_dump(v, sort_keys=False, allow_unicode=True, width=110)


def validate_table_yaml(table: str, text: str) -> dict:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML: {str(e)[:200]}") from None
    if not isinstance(doc, dict):
        raise ValueError("The YAML must be a mapping.")
    schema = introspect()
    if table not in schema:
        raise ValueError(f"Unknown table: {table}")
    if doc.get("table") != table:
        raise ValueError(f"'table' must be '{table}'.")
    for key in ("description", "concept"):
        if key in doc and not (isinstance(doc[key], str) and doc[key].strip()):
            raise ValueError(f"'{key}' must be a non-empty string.")
    if "synonyms" in doc and not (isinstance(doc["synonyms"], list) and all(isinstance(s, str) for s in doc["synonyms"])):
        raise ValueError("'synonyms' must be a list of strings.")
    real = {c["name"] for c in schema[table]["columns"]}
    if not isinstance(doc.get("columns", []), list):
        raise ValueError("'columns' must be a list.")
    for c in doc.get("columns") or []:
        if not isinstance(c, dict) or c.get("name") not in real:
            raise ValueError(f"Unknown column in {table}: {c.get('name') if isinstance(c, dict) else c}")
    return doc


def save_table_yaml(table: str, text: str, use_neo4j: bool = True) -> dict:
    validate_table_yaml(table, text)
    with _lock:
        _tables_dir().mkdir(parents=True, exist_ok=True)
        (_tables_dir() / f"{table}.yaml").write_text(text, encoding="utf-8")
        # recompile + re-embed only docs whose text changed (this table) + resync the small BL graph
        return {"table": table, "saved": True, "rebuild": build(use_llm=False, use_neo4j=use_neo4j)}
