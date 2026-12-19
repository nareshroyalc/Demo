"""Data-driven RBAC enforcement: scope resolution (versioned cache), SQL rewrite (sqlglot), masking, doc filter,
and ONE wrapper around every agent/MCP tool (SmartHub _wrap_tool_with_data_scope pattern).

Modes (DATA_SCOPE_MODE): off (pass-through), shadow (decide + audit, never block), on (default: enforce).
Fail closed: no principal, or any policy-DB error -> deny-all scope. Denials use one fixed text that names nothing.
"""
from __future__ import annotations

import contextvars
import functools
import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

import sqlglot
from sqlglot import exp
from sqlalchemy import select

from types import SimpleNamespace

from . import db, observability, permissions, retrieval, semantic_layer

DENIAL = "This information is not available for your access level."
MASK = "***MASKED***"
MODE = os.getenv("DATA_SCOPE_MODE", "on").strip().lower()


@dataclass
class Principal:
    user_id: str | None
    roles: list[str]
    attributes: dict = field(default_factory=dict)


current_principal: contextvars.ContextVar[Principal | None] = contextvars.ContextVar("principal", default=None)


def service_principal() -> Principal:
    """/mcp callers (service token) act as MCP_SERVICE_ROLE (default admin = previous behaviour)."""
    return Principal(None, [os.getenv("MCP_SERVICE_ROLE", "admin").strip() or "admin"])


@dataclass
class Scope:
    resolved: bool
    roles: list[str] = field(default_factory=list)
    is_admin: bool = False
    tables: dict[str, set | None] = field(default_factory=dict)  # table -> allowed columns (None = all)
    row_filters: dict[str, list[list[dict]]] = field(default_factory=dict)  # table -> OR of AND-groups
    masks: dict[str, set] = field(default_factory=dict)
    doc_classes: set = field(default_factory=set)
    docs: dict[str, str] = field(default_factory=dict)  # doc -> classification
    personas: set = field(default_factory=set)  # from persona permissions
    skills: set = field(default_factory=set)
    tools: set = field(default_factory=set)
    custom: set = field(default_factory=set)
    version: int = 0

    def can_tool(self, name: str) -> bool:
        return self.is_admin or name in self.tools

    def can_doc(self, doc: str) -> bool:
        return self.is_admin or self.docs.get(doc, "unclassified") in self.doc_classes


DENY_ALL = Scope(resolved=False)
_cache: dict[tuple, tuple[int, Scope]] = {}
_lock = threading.Lock()


def _resolve_value(v: Any, attrs: dict) -> Any:
    if isinstance(v, str) and v.startswith("$user."):
        return attrs.get(v[6:])  # missing attribute -> None -> matches nothing
    return v


def resolve(p: Principal | None) -> Scope:
    if p is None:
        return DENY_ALL
    key = (p.user_id, tuple(sorted(p.roles)), json.dumps(p.attributes, sort_keys=True, default=str))
    try:
        with db.session() as s:
            ver = db.current_version(s)
            hit = _cache.get(key)
            if hit and hit[0] == ver:
                return hit[1]
            roles = p.roles
            if p.user_id:  # roles/attributes always fresh from the DB, never from the token
                roles = list(s.execute(select(db.UserRole.role).where(db.UserRole.user_id == p.user_id)).scalars())
                u = s.get(db.User, p.user_id)
                p.attributes = (u.attributes or {}) if u else {}
            sc = Scope(resolved=True, roles=roles, is_admin="admin" in roles, version=ver)
            sc.docs = {d.doc: d.classification for d in s.execute(select(db.DocClass)).scalars()}
            # Role grants come from the dynamic permission catalog (permissions + role_permissions, enabled only);
            # user-scoped row policies stay in row_policies. Deny by default: nothing attached = nothing granted.
            pg = permissions.role_grants(s, roles)
            sc.doc_classes, sc.personas, sc.skills, sc.tools, sc.custom = (
                pg["doc_classes"], pg["personas"], pg["skills"], pg["tools"], pg["custom"])
            merged: dict[tuple, set | None] = {}
            for g in pg["tables"]:  # one entry per (role, table): column grants union, a table grant = all columns
                k = (g.role, g.table_name)
                prev = merged.get(k, set())
                merged[k] = None if (g.columns is None or prev is None) else (prev | set(g.columns))
            grants = [SimpleNamespace(role=r, table_name=t, columns=sorted(c) if c else None) for (r, t), c in merged.items()]
            pols = [x for x in s.execute(select(db.RowPolicy).where(db.RowPolicy.subject_type == "user")).scalars()] + pg["row_filters"]
            masks = pg["masks"]
        groups: dict[str, list | None] = {}
        mask_sets: dict[str, list[set]] = {}
        for g in grants:
            cols = set(g.columns) if g.columns else None
            prev = sc.tables.get(g.table_name, set())
            sc.tables[g.table_name] = None if (cols is None or prev is None) else (prev | cols)
            role_filters = [_pol(x, p.attributes) for x in pols if x.subject_type == "role" and x.subject == g.role and x.table_name == g.table_name]
            if not role_filters:
                groups[g.table_name] = None  # one unrestricted role is enough
            elif groups.get(g.table_name, []) is not None:
                groups.setdefault(g.table_name, []).append(role_filters)
            mask_sets.setdefault(g.table_name, []).append({m.column_name for m in masks if m.role == g.role and m.table_name == g.table_name})
        for t, gs in groups.items():
            user_f = [_pol(x, p.attributes) for x in pols if x.subject_type == "user" and x.subject == p.user_id and x.table_name == t]
            if gs is not None or user_f:
                sc.row_filters[t] = [g + user_f for g in gs] if gs is not None else [user_f]
        sc.masks = {t: set.intersection(*ms) for t, ms in mask_sets.items() if ms and set.intersection(*ms)}  # masked only if every granting role masks it
        # policies on tables that are not granted but used as via-filters (e.g. customers for support_tickets)
        for x in pols:
            if x.subject_type == "role" and x.subject in roles and x.table_name not in sc.row_filters and x.table_name not in groups:
                sc.row_filters.setdefault(x.table_name, [[]])[0].append(_pol(x, p.attributes))
        with _lock:
            _cache[key] = (ver, sc)
        return sc
    except Exception as e:
        print(f"guard: scope resolution failed ({type(e).__name__}); denying all", flush=True)
        return DENY_ALL


def _pol(x: db.RowPolicy, attrs: dict) -> dict:
    vals = [v for v in (_resolve_value(v, attrs) for v in (x.allowed_values or [])) if v is not None]
    return {"column": x.column_name, "values": vals, "via_table": x.via_table, "via_column": x.via_column}


# ---------------------------------------------------------------------------------------- SQL guard (sqlglot)
class SqlDenied(Exception):
    pass


_BAD_NODES = tuple(t for t in (getattr(exp, n, None) for n in (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command", "Pragma", "Attach", "Detach", "Merge", "Transaction",
    "Commit", "Rollback", "Use", "Set", "LoadData")) if isinstance(t, type))
_BAD_FUNCS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "sqlite_offset"}
_cols_cache: dict[str, list[str]] = {}


def real_columns() -> dict[str, list[str]]:
    if not _cols_cache:
        with retrieval._ro_conn() as con:
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                _cols_cache[t] = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
    return _cols_cache


def _lit(v: Any) -> exp.Expression:
    return exp.Literal.number(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else exp.Literal.string(str(v))


def _condition(table: str, sc: Scope, depth: int = 0) -> exp.Expression | None:
    groups = sc.row_filters.get(table)
    if not groups:
        return None
    if depth > 3:
        return exp.false()
    ors = []
    for g in groups:
        ands = []
        for f in g:
            col = exp.column(f["column"], table=table, quoted=True)
            if f.get("via_table"):
                inner = exp.select(exp.column(f["via_column"], quoted=True)).from_(exp.to_table(f["via_table"], quoted=True))
                c = _condition(f["via_table"], sc, depth + 1)
                ands.append(col.isin(query=inner.where(c) if c is not None else inner))
            else:
                ands.append(col.isin(*[_lit(v) for v in f["values"]]) if f["values"] else exp.false())
        ors.append(exp.and_(*ands) if ands else exp.true())
    return exp.or_(*ors)


def _table_subquery(table: str, sc: Scope) -> exp.Select:
    allowed, masked = sc.tables.get(table), sc.masks.get(table, set())
    proj = []
    for c in real_columns()[table]:
        if allowed is not None and c not in allowed:
            continue
        proj.append(exp.alias_(exp.Literal.string(MASK), c, quoted=True) if c in masked else exp.column(c, quoted=True))
    q = exp.select(*proj).from_(exp.to_table(table, quoted=True))
    cond = _condition(table, sc)
    return q.where(cond) if cond is not None else q


def rewrite_sql(sql: str, sc: Scope) -> tuple[str, dict]:
    """Return (safe SQL, info). Raises SqlDenied (message is safe to show) for anything not allowed."""
    try:
        stmts = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except Exception:
        raise SqlDenied("Could not parse the query; send ONE SQLite SELECT.")
    if len(stmts) != 1:
        raise SqlDenied("Only a single statement is allowed.")
    tree = stmts[0]
    if not isinstance(tree, exp.Query) or any(isinstance(n, _BAD_NODES) for n in tree.walk()):
        raise SqlDenied("Only read-only SELECT queries are allowed.")
    for fn in tree.find_all(exp.Anonymous):
        if str(fn.name).lower() in _BAD_FUNCS or str(fn.name).lower().startswith("pragma"):
            raise SqlDenied("Only read-only SELECT queries are allowed.")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    real = {t.lower(): t for t in real_columns()}
    if ctes & set(real):
        raise SqlDenied("A CTE may not reuse a table name.")
    info = {"tables": set(), "masked": set(), "filtered": set()}
    for node in list(tree.find_all(exp.Table)):
        name = (node.name or "").lower()
        if name in ctes and not node.db:
            continue
        if node.db and node.db.lower() != "main" or name not in real:
            raise SqlDenied(DENIAL)
        t = real[name]
        if not sc.is_admin and t not in sc.tables:
            raise SqlDenied(DENIAL)
        info["tables"].add(t)
        if sc.is_admin:
            continue
        info["masked"] |= {f"{t}.{c}" for c in sc.masks.get(t, set())}
        if sc.row_filters.get(t):
            info["filtered"].add(t)
        alias = node.alias or node.name
        node.replace(exp.Subquery(this=_table_subquery(t, sc), alias=exp.TableAlias(this=exp.to_identifier(alias, quoted=True))))
    return tree.sql(dialect="sqlite"), info


# ---------------------------------------------------------------------------------------- guarded tools
def _sql_rows(sql: str, sc: Scope, max_rows: int | None = None) -> tuple[dict, dict]:
    safe, info = rewrite_sql(sql, sc)
    return retrieval.execute_select(safe, max_rows), info


def _search_docs(sc: Scope, query: str, k: int = 5, doc: str | None = None):
    res = retrieval.search_docs(query, 10, doc)
    ok = [r for r in res if sc.can_doc(r["doc"])]
    return {"results": ok[: max(1, min(int(k or 5), 10))]}, {"hidden": len(res) - len(ok)}


def _list_documents(sc: Scope):
    docs = [{**d, "classification": sc.docs.get(d["doc"], "unclassified")} for d in retrieval.list_documents() if sc.can_doc(d["doc"])]
    return {"documents": docs}, {}


def _get_document_page(sc: Scope, doc: str, page: int):
    if not sc.can_doc(doc):
        raise SqlDenied(DENIAL)
    return retrieval.get_document_page(doc, int(page)), {"doc": doc}


def _find_relevant_tables(sc: Scope, question: str, k: int = 3):
    """Semantic layer: only the tables/columns/joins relevant to the question that this scope may see."""
    res = semantic_layer.find_relevant_tables(question, k, sc)
    return res, {"tables": [t["table"] for t in res["tables"]], "retrieval": res.get("retrieval"), "graph": res.get("graph")}


def _list_tables(sc: Scope, question: str | None = None):
    if question:
        return _find_relevant_tables(sc, question)
    out = []
    for t in sorted(real_columns()):
        if sc.is_admin or t in sc.tables:
            r, _ = _sql_rows(f'SELECT COUNT(*) FROM "{t}"', sc)
            out.append({"table": t, "rows": r["rows"][0][0] if r.get("rows") else None})
    return {"tables": out}, {}


def _describe_table(sc: Scope, table: str, sample_rows: int = 3):
    if table not in real_columns() or not (sc.is_admin or table in sc.tables):
        raise SqlDenied(DENIAL)
    full = retrieval.describe_table(table, 0)
    allowed = None if sc.is_admin else sc.tables.get(table)
    cols = [c for c in full["columns"] if allowed is None or c["name"] in allowed]
    def _ref_ok(ref: str) -> bool:  # the referenced table AND column must be visible too (no hidden-column names)
        rt, _, rc = ref.partition(".")
        return sc.is_admin or (rt in sc.tables and (sc.tables[rt] is None or rc in sc.tables[rt]))
    fks = [f for f in full["foreign_keys"] if (allowed is None or f["column"] in allowed) and _ref_ok(f["references"])]
    r, info = _sql_rows(f'SELECT * FROM "{table}" LIMIT {max(0, min(int(sample_rows), 5))}', sc)
    sample = [dict(zip(r.get("columns", []), row)) for row in r.get("rows", [])]
    return {"table": table, "columns": cols, "foreign_keys": fks, "sample_rows": sample}, info


def _run_sql(sc: Scope, sql: str, max_rows: int | None = None):
    return _sql_rows(sql, sc, max_rows)


GUARDED: dict[str, Callable] = {
    "search_docs": _search_docs, "list_documents": _list_documents, "get_document_page": _get_document_page,
    "list_tables": _list_tables, "describe_table": _describe_table, "run_sql": _run_sql,
    "find_relevant_tables": _find_relevant_tables,
}
RAW: dict[str, Callable] = {  # used only in mode=off / shadow
    "search_docs": lambda query, k=5, doc=None: {"results": retrieval.search_docs(query, k, doc)},
    "list_documents": lambda: {"documents": retrieval.list_documents()},
    "get_document_page": lambda doc, page: retrieval.get_document_page(doc, int(page)),
    "list_tables": lambda question=None: (semantic_layer.find_relevant_tables(question) if question
                                          else {"tables": retrieval.list_tables()}),
    "find_relevant_tables": lambda question, k=3: semantic_layer.find_relevant_tables(question, k),
    "describe_table": lambda table, sample_rows=3: retrieval.describe_table(table, sample_rows),
    "run_sql": lambda sql, max_rows=None: retrieval.run_sql(sql, max_rows),
}


def _wrap(name: str, impl: Callable) -> Callable:
    @functools.wraps(impl)
    def wrapped(*, principal: Principal | None = None, **kwargs) -> dict:
        p = principal or current_principal.get()
        with observability.span(f"tool.{name}", "TOOL", kwargs) as sp:
            if MODE == "off":
                return RAW[name](**kwargs)
            sc = resolve(p)
            decision, info, result = "ALLOW", {}, None
            try:
                if not sc.resolved:
                    raise SqlDenied(DENIAL)
                result, info = impl(sc, **kwargs)
                if info.get("masked"):
                    decision = "MASK"
            except SqlDenied as e:
                decision, result = "DENY", {"error": str(e)}
            except TypeError:
                decision, result = "DENY", {"error": "Invalid tool arguments."}
            meta = {k: sorted(v) if isinstance(v, set) else v for k, v in info.items()}
            db.audit(decision if MODE == "on" else f"SHADOW_{decision}", p.user_id if p else None, sc.roles, f"tool:{name}",
                     observability.trace_id(), mode=MODE, **meta)
            observability.rbac_event(name, decision, sc.roles, meta)
            sp.set_outputs({"decision": decision, **meta})
            if MODE == "shadow":
                return RAW[name](**kwargs)
            return result

    wrapped.__guarded__ = True
    return wrapped


TOOLS: dict[str, Callable] = {n: _wrap(n, f) for n, f in GUARDED.items()}


def call(name: str, args: dict, principal: Principal | None = None, check_tool: bool | None = None) -> dict:
    """The single entry point every engine and /mcp uses.

    check_tool (default: True when the principal comes from the agent's context, i.e. principal is None): the role
    must hold the tool:<name> permission. UI data endpoints pass an explicit principal and are governed by the data
    grants only (table/column/row/mask), as before."""
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": DENIAL}
    if (principal is None if check_tool is None else check_tool) and MODE == "on":
        p = principal or current_principal.get()
        sc = resolve(p)
        if sc.resolved and not sc.can_tool(name):
            db.audit("DENY", p.user_id if p else None, sc.roles, f"tool:{name}", observability.trace_id(), reason="tool not permitted")
            return {"error": DENIAL}
    return fn(principal=principal, **{k: v for k, v in (args or {}).items()})
