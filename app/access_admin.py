"""Admin APIs for dynamic permissions, role access, effective-access preview, and persona/skill detail.

All routes are admin-only (auth.require_admin). Every write commits in one transaction that bumps data_access_version,
so guard.resolve() re-reads the grants on the next request: no restart, no re-login. Each change is audited.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import auth, db, permissions, personas

router = APIRouter(prefix="/api/admin", tags=["admin-access"], dependencies=[Depends(auth.require_admin)])


class PermissionIn(BaseModel):
    type: str
    resource: str  # persona id, skill, tool, table, doc classification, or the custom key
    column: Optional[str] = None  # column / mask / row_filter
    values: Optional[list[Any]] = None  # row_filter literals or "$user.<attr>"
    via_table: Optional[str] = None  # row_filter through another table's key
    via_column: Optional[str] = None
    description: str = ""
    enabled: bool = True
    roles: list[str] = Field(default_factory=list)  # optional: attach right away


class PermissionPatch(BaseModel):
    description: Optional[str] = None
    enabled: Optional[bool] = None


class RoleIn(BaseModel):
    name: str
    description: str = ""


def _skills() -> list[dict]:
    from . import agent  # lazy: agent pulls in the LLM client modules

    return agent.load_skills()


def _validate(b: PermissionIn) -> tuple[str, str, dict | None]:
    t, r = b.type.strip().lower(), b.resource.strip()
    if t not in permissions.TYPES:
        raise HTTPException(400, f"type must be one of {list(permissions.TYPES)}")
    if not r:
        raise HTTPException(400, "resource is required")
    if t == "persona" and r not in {p["id"] for p in personas.load_personas()}:
        raise HTTPException(400, f"unknown persona '{r}'")
    if t == "tool" and r not in personas.ALL_TOOLS:
        raise HTTPException(400, f"unknown tool '{r}'; valid: {list(personas.ALL_TOOLS)}")
    if t == "skill" and r not in {s["name"] for s in _skills()}:
        raise HTTPException(400, f"unknown skill '{r}'")
    if t == "document" and r not in permissions.DOC_CLASSES:
        raise HTTPException(400, f"document classification must be one of {list(permissions.DOC_CLASSES)}")
    cfg: dict | None = None
    if t in permissions.DATA_TYPES:
        from . import guard

        cols = guard.real_columns()
        if r not in cols:
            raise HTTPException(400, f"unknown table '{r}'")
        if t != "table":
            if not b.column or b.column not in cols[r]:
                raise HTTPException(400, f"column must be one of {cols[r]}")
            cfg = {"column": b.column}
        if t == "row_filter":
            if b.via_table:
                if b.via_table not in cols or b.via_column not in cols[b.via_table]:
                    raise HTTPException(400, "via_table/via_column must name a real table and column")
                cfg.update(via_table=b.via_table, via_column=b.via_column)
            elif not b.values:
                raise HTTPException(400, "row_filter needs values (e.g. [\"East\"] or [\"$user.region\"]) or via_table/via_column")
            else:
                cfg["values"] = list(b.values)
    return t, r, cfg


def _holders(s) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for pid, role in s.execute(select(db.RolePermission.permission_id, db.RolePermission.role).order_by(db.RolePermission.role)):
        out.setdefault(pid, []).append(role)
    return out


def _audit(event: str, actor: dict, target: str, **details: Any) -> None:
    db.audit(event, actor["id"], actor["roles"], target, actor_email=actor["email"], **details)


# ------------------------------------------------------------------------------------------ permissions CRUD
@router.get("/permissions")
def list_permissions(type: str | None = None, q: str | None = None):
    with db.session() as s:
        stmt = select(db.Permission).order_by(db.Permission.type, db.Permission.key)
        if type:
            stmt = stmt.where(db.Permission.type == type)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(func.lower(db.Permission.key).like(like) | func.lower(db.Permission.description).like(like))
        holders = _holders(s)
        return [permissions.to_dict(p, holders.get(p.id, [])) for p in s.execute(stmt).scalars()]


@router.post("/permissions", status_code=201)
def create_permission(body: PermissionIn, actor: dict = Depends(auth.current_user)):
    t, r, cfg = _validate(body)
    key = permissions.build_key(t, r, cfg)
    with db.session() as s:
        if s.execute(select(db.Permission).where(db.Permission.key == key)).scalar_one_or_none():
            raise HTTPException(409, f"permission '{key}' already exists")
        valid = set(s.execute(select(db.Role.name)).scalars())
        if not set(body.roles) <= valid:
            raise HTTPException(400, f"unknown role; valid: {sorted(valid)}")
        p = db.Permission(key=key, type=t, resource=r, config=cfg, description=body.description, enabled=body.enabled,
                          created_by=actor["email"])
        s.add(p)
        s.flush()
        for role in body.roles:
            permissions.attach(s, role, p, actor["email"])
        s.commit()
        out = permissions.to_dict(p, sorted(body.roles))
    _audit("PERMISSION_CREATED", actor, f"permission:{key}", attached_to=body.roles)
    return out


@router.patch("/permissions/{pid}")
def update_permission(pid: int, body: PermissionPatch, actor: dict = Depends(auth.current_user)):
    with db.session() as s:
        p = s.get(db.Permission, pid) or _404("permission")
        changes = body.model_dump(exclude_none=True)
        for k, v in changes.items():
            setattr(p, k, v)
        s.commit()
        out = permissions.to_dict(p, _holders(s).get(p.id, []))
    _audit("PERMISSION_UPDATED", actor, f"permission:{out['key']}", **changes)
    return out


@router.delete("/permissions/{pid}")
def delete_permission(pid: int, actor: dict = Depends(auth.current_user)):
    with db.session() as s:
        p = s.get(db.Permission, pid) or _404("permission")
        key, roles = p.key, _holders(s).get(p.id, [])
        for link in s.execute(select(db.RolePermission).where(db.RolePermission.permission_id == pid)).scalars():
            s.delete(link)
        s.delete(p)
        s.commit()
    _audit("PERMISSION_DELETED", actor, f"permission:{key}", detached_from=roles)
    return {"ok": True}


def _404(what: str):
    raise HTTPException(404, f"no such {what}")


# ------------------------------------------------------------------------------------------ roles
@router.get("/role-access")
def role_access():
    """Every role with its attached permissions (grouped client-side by type) and its user count."""
    with db.session() as s:
        perms = {p.id: p for p in s.execute(select(db.Permission)).scalars()}
        counts = dict(s.execute(select(db.UserRole.role, func.count()).group_by(db.UserRole.role)).all())
        links: dict[str, list[int]] = {}
        for role, pid in s.execute(select(db.RolePermission.role, db.RolePermission.permission_id)):
            links.setdefault(role, []).append(pid)
        return [{"name": r.name, "description": r.description, "users": counts.get(r.name, 0),
                 "permissions": sorted((permissions.to_dict(perms[i]) for i in links.get(r.name, [])), key=lambda d: (d["type"], d["key"]))}
                for r in s.execute(select(db.Role).order_by(db.Role.name)).scalars()]


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, actor: dict = Depends(auth.current_user)):
    name = body.name.strip().lower().replace(" ", "_")
    if not name or len(name) > 50:
        raise HTTPException(400, "role name is required (max 50 characters)")
    with db.session() as s:
        if s.get(db.Role, name):
            raise HTTPException(409, f"role '{name}' already exists")
        s.add(db.Role(name=name, description=body.description))
        s.commit()
    _audit("ROLE_CREATED", actor, f"role:{name}")
    return {"name": name, "description": body.description, "users": 0, "permissions": []}


@router.put("/roles/{role}/permissions/{pid}")
def attach_permission(role: str, pid: int, actor: dict = Depends(auth.current_user)):
    with db.session() as s:
        if not s.get(db.Role, role):
            _404("role")
        p = s.get(db.Permission, pid) or _404("permission")
        try:
            created = permissions.attach(s, role, p, actor["email"])
            s.commit()
        except IntegrityError:
            raise HTTPException(400, "could not attach")
        key = p.key
    if created:
        _audit("PERMISSION_ATTACHED", actor, f"role:{role}", permission=key)
    return {"role": role, "permission_id": pid, "key": key, "attached": True, "changed": created}


@router.delete("/roles/{role}/permissions/{pid}")
def detach_permission(role: str, pid: int, actor: dict = Depends(auth.current_user)):
    with db.session() as s:
        p = s.get(db.Permission, pid) or _404("permission")
        removed = permissions.detach(s, role, pid)
        s.commit()
        key = p.key
    if removed:
        _audit("PERMISSION_DETACHED", actor, f"role:{role}", permission=key)
    return {"role": role, "permission_id": pid, "key": key, "attached": False, "changed": removed}


# ------------------------------------------------------------------------------------------ effective access
@router.get("/access/preview")
def access_preview(role: str | None = None, user: str | None = None):
    """What a role (alone) or a user (all their roles + attributes) can use right now, resolved exactly as the
    guard does at request time. For a role preview, $user.<attr> row filters resolve to nothing (no user)."""
    from . import guard

    with db.session() as s:
        if user:
            u = s.get(db.User, user) or (s.execute(select(db.User).where(db.User.email == user.lower())).scalar_one_or_none()) or _404("user")
            principal, subject = guard.Principal(u.id, []), {"user": u.id, "email": u.email, "attributes": u.attributes or {}}
        elif role:
            if not s.get(db.Role, role):
                _404("role")
            principal, subject = guard.Principal(None, [role]), {"role": role}
        else:
            raise HTTPException(400, "pass ?role= or ?user=")
    sc = guard.resolve(principal)
    if not sc.resolved:
        raise HTTPException(500, "scope resolution failed")
    cols = guard.real_columns()
    if sc.is_admin:
        all_personas = sorted(p["id"] for p in personas.load_personas())
        tables = [{"table": t, "columns": None, "row_filters": [], "masked": []} for t in sorted(cols)]
        return {"subject": {**subject, "roles": sc.roles}, "is_admin": True, "personas": all_personas,
                "skills": sorted(k["name"] for k in _skills()), "tools": list(personas.ALL_TOOLS), "tables": tables,
                "documents": list(permissions.DOC_CLASSES), "custom": sorted(sc.custom), "version": sc.version}
    tables = [{"table": t, "columns": sorted(c) if c is not None else None, "row_filters": sc.row_filters.get(t, []),
               "masked": sorted(sc.masks.get(t, set()))} for t, c in sorted(sc.tables.items())]
    return {"subject": {**subject, "roles": sc.roles}, "is_admin": False, "personas": sorted(sc.personas),
            "skills": sorted(sc.skills), "tools": sorted(sc.tools), "tables": tables, "documents": sorted(sc.doc_classes),
            "custom": sorted(sc.custom), "version": sc.version}


# ------------------------------------------------------------------------------------------ personas & skills detail
def _grant_index(s, ptype: str) -> dict[str, dict]:
    holders = _holders(s)
    return {p.resource: {"permission_id": p.id, "enabled": p.enabled, "roles": holders.get(p.id, [])}
            for p in s.execute(select(db.Permission).where(db.Permission.type == ptype)).scalars()}


@router.get("/personas")
def admin_personas():
    skills = {k["name"]: k["description"] for k in _skills()}
    with db.session() as s:
        idx = _grant_index(s, "persona")
    out = []
    for p in personas.load_personas():
        g = idx.get(p["id"], {"permission_id": None, "enabled": False, "roles": []})
        body = p["instructions"]
        out.append({**p, "summary": body.split("\n\n")[0][:300], "skill_details": [{"name": k, "description": skills.get(k, "")} for k in p["skills"]],
                    "roles": g["roles"] if g["enabled"] else [], "permission_id": g["permission_id"], "permission_enabled": g["enabled"]})
    return out


@router.get("/skills")
def admin_skills():
    people = personas.load_personas()
    with db.session() as s:
        idx = _grant_index(s, "skill")
    out = []
    for k in _skills():
        g = idx.get(k["name"], {"permission_id": None, "enabled": False, "roles": []})
        users = [p for p in people if k["name"] in p["skills"]]
        out.append({"name": k["name"], "description": k["description"], "body": k.get("body", ""),
                    "personas": [{"id": p["id"], "name": p["name"]} for p in users],
                    "tools": sorted({t for p in users for t in p["tools"]}),
                    "roles": g["roles"] if g["enabled"] else [], "permission_id": g["permission_id"], "permission_enabled": g["enabled"]})
    return out


# ------------------------------------------------------------------------------------------ Level 2: data access
# Per role x table: table grant (all columns) or column grants, row filters and masks. The editor reads the role's
# attached data permissions and saves one table's policy atomically (one transaction -> one version bump, audited).
class RowFilterIn(BaseModel):
    column: str
    values: Optional[list[Any]] = None
    via_table: Optional[str] = None
    via_column: Optional[str] = None


class TablePolicyIn(BaseModel):
    access: bool = False
    columns: list[str] = Field(default_factory=list)  # empty = all columns (table grant)
    masks: list[str] = Field(default_factory=list)
    row_filters: list[RowFilterIn] = Field(default_factory=list)


def _data_links(s, role: str) -> dict[str, list[db.Permission]]:
    rows = s.execute(select(db.Permission).join(db.RolePermission, db.RolePermission.permission_id == db.Permission.id)
                     .where(db.RolePermission.role == role, db.Permission.type.in_(permissions.DATA_TYPES))).scalars()
    out: dict[str, list[db.Permission]] = {}
    for p in rows:
        out.setdefault(p.resource, []).append(p)
    return out


def _table_policy(table: str, cols: list[str], perms: list[db.Permission]) -> dict:
    def on(t: str) -> list[db.Permission]:
        return [p for p in perms if p.type == t]
    table_grant, col_grants = on("table"), on("column")
    return {"table": table, "columns": cols,
            "access": bool(table_grant or col_grants), "all_columns": bool(table_grant),
            "granted_columns": sorted({(p.config or {}).get("column") for p in col_grants}) if not table_grant else [],
            "masks": sorted({(p.config or {}).get("column") for p in on("mask")}),
            "row_filters": [{"id": p.id, "key": p.key, **{k: (p.config or {}).get(k) for k in ("column", "values", "via_table", "via_column")}}
                            for p in on("row_filter")],
            "disabled": sorted(p.key for p in perms if not p.enabled)}


@router.get("/data-access")
def data_access(role: str):
    """The role's data policy for every table of the demo database (tables without a grant = denied by default)."""
    from . import guard

    with db.session() as s:
        if not s.get(db.Role, role):
            _404("role")
        links = _data_links(s, role)
        cols = guard.real_columns()
        return {"role": role, "is_admin": role == "admin", "version": db.current_version(s),
                "tables": [_table_policy(t, cols[t], links.get(t, [])) for t in sorted(cols)]}


@router.put("/data-access/{role}/{table}")
def save_table_policy(role: str, table: str, body: TablePolicyIn, actor: dict = Depends(auth.current_user)):
    """Replace the role's data permissions on one table in one transaction: table grant (no columns) or column grants,
    masks, row filters. Row filters are kept even without access (they can serve as a 'via' filter for a child table)."""
    from . import guard

    cols = guard.real_columns()
    if table not in cols:
        _404("table")
    bad = [c for c in [*body.columns, *body.masks] if c not in cols[table]]
    if bad:
        raise HTTPException(400, f"unknown column(s) {bad}; valid: {cols[table]}")
    specs: list[tuple[str, dict | None]] = []
    if body.access:
        specs += [("table", None)] if not body.columns else [("column", {"column": c}) for c in sorted(set(body.columns))]
        specs += [("mask", {"column": c}) for c in sorted(set(body.masks))]
    for f in body.row_filters:
        _, _, cfg = _validate(PermissionIn(type="row_filter", resource=table, column=f.column, values=f.values,
                                           via_table=f.via_table or None, via_column=f.via_column or None))
        specs.append(("row_filter", cfg))
    with db.session() as s:
        if not s.get(db.Role, role):
            _404("role")
        current = {p.key: p for p in _data_links(s, role).get(table, [])}
        wanted = {permissions.build_key(t, table, c): (t, c) for t, c in specs}
        added, removed = sorted(set(wanted) - set(current)), sorted(set(current) - set(wanted))
        for k in removed:
            permissions.detach(s, role, current[k].id)
        for k in added:
            t, c = wanted[k]
            permissions.attach(s, role, permissions.ensure(s, t, table, c, f"{t} on {table} (data access editor)", actor["email"]), actor["email"])
        s.commit()
        links = _data_links(s, role)
        out = {**_table_policy(table, cols[table], links.get(table, [])), "added": added, "removed": removed,
               "version": db.current_version(s)}
    if added or removed:
        _audit("DATA_POLICY_SAVED", actor, f"role:{role}", table=table, added=added, removed=removed)
    return out


# ------------------------------------------------------------------------------------------ data access tester
class SqlTestIn(BaseModel):
    sql: str
    user: Optional[str] = None  # user id or email
    role: Optional[str] = None
    max_rows: int = 20


def _principal_for(s, user: str | None, role: str | None):
    from . import guard

    if user:
        u = s.get(db.User, user) or s.execute(select(db.User).where(db.User.email == user.lower())).scalar_one_or_none() or _404("user")
        return guard.Principal(u.id, []), {"user": u.id, "email": u.email, "attributes": u.attributes or {}}
    if role:
        if not s.get(db.Role, role):
            _404("role")
        return guard.Principal(None, [role]), {"role": role}
    raise HTTPException(400, "pass user or role")


def _explain(sql: str, sc, sql_error: str | None = None) -> list[str]:
    """Plain-words reasons for a denial (admin-only, so naming tables/columns is fine)."""
    import sqlglot
    from sqlglot import exp
    from . import guard

    real = {t.lower(): t for t in guard.real_columns()}
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except Exception:
        return ["The query could not be parsed. Send one SQLite SELECT."]
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used, out = {}, []
    for node in tree.find_all(exp.Table):
        n = (node.name or "").lower()
        if n in ctes:
            continue
        if n not in real:
            out.append(f"'{node.name}' is not a table in the demo database (system tables are never readable).")
            continue
        t = real[n]
        used[(node.alias or node.name).lower()] = t
        if t not in sc.tables:
            out.append(f"No table or column grant on '{t}' for role(s) {', '.join(sc.roles) or '(none)'}: denied by default.")
    for col in tree.find_all(exp.Column):
        name, qual = col.name, (col.table or "").lower()
        cands = [used[qual]] if qual in used else list(used.values())
        for t in cands:
            allowed = sc.tables.get(t, "n/a")
            if allowed not in (None, "n/a") and name in guard.real_columns()[t] and name not in allowed:
                out.append(f"Column '{t}.{name}' is not granted (the role sees only {', '.join(sorted(allowed))}).")
    if sql_error and not out:
        out.append(sql_error)
    return list(dict.fromkeys(out))


@router.post("/access/test-sql")
def access_test_sql(body: SqlTestIn, actor: dict = Depends(auth.current_user)):
    """Run a SELECT as a user/role through the same guard as run_sql (rewrite_sql + read-only execute). Never writes."""
    from . import guard, retrieval

    with db.session() as s:
        principal, subject = _principal_for(s, body.user, body.role)
    sc = guard.resolve(principal)
    if not sc.resolved:
        raise HTTPException(500, "scope resolution failed")
    out: dict[str, Any] = {"subject": {**subject, "roles": sc.roles}, "is_admin": sc.is_admin, "sql": body.sql}
    try:
        safe, info = guard.rewrite_sql(body.sql, sc)
    except guard.SqlDenied as e:
        out.update(allowed=False, error=str(e), rewritten_sql=None, explanation=_explain(body.sql, sc))
    else:
        res = retrieval.execute_select(safe, max(1, min(int(body.max_rows or 20), 20)))
        out.update(rewritten_sql=safe, info={k: sorted(v) for k, v in info.items()})
        if "error" in res:
            out.update(allowed=False, error=res["error"], explanation=_explain(body.sql, sc, res["error"]))
        else:
            out.update(allowed=True, columns=res.get("columns", []), rows=res.get("rows", [])[:20],
                       truncated=res.get("truncated", False))
    _audit("ACCESS_TEST_SQL", actor, f"{'user:' + subject['user'] if 'user' in subject else 'role:' + subject['role']}",
           allowed=out["allowed"])
    return out


# ------------------------------------------------------------------------------------------ "My access" (any user)
me_router = APIRouter(prefix="/api/me", tags=["me"])


def _filter_words(groups: list[list[dict]], visible: set[str]) -> list[str]:
    """OR-groups of AND-filters -> sentences. A 'via' table the user cannot see is never named."""
    def one(f: dict) -> str:
        if f.get("via_table"):
            if f["via_table"] in visible:
                return f"{f['column']} matches a {f['via_table']}.{f['via_column']} you can see"
            return f"{f['column']} belongs to records you are allowed to see"
        v = f.get("values") or []
        if not v:
            return f"{f['column']} matches nothing (no value set for your account)"
        return f"{f['column']} = {v[0]}" if len(v) == 1 else f"{f['column']} is one of {', '.join(map(str, v))}"
    out = []
    for g in groups:
        out.append("All rows" if not g else "Only rows where " + " and ".join(one(f) for f in g))
    return out


@me_router.get("/access")
def my_access(user: dict = Depends(auth.current_user)):
    """The caller's own effective access (same resolver as the admin preview). Hidden tables are only counted."""
    from . import guard

    sc = guard.resolve(guard.Principal(user["id"], user["roles"], user["attributes"]))
    if not sc.resolved:
        raise HTTPException(500, "scope resolution failed")
    cols = guard.real_columns()
    names = {p["id"]: p["name"] for p in personas.load_personas()}
    base = {"user": {"email": user["email"], "full_name": user.get("full_name"), "attributes": user.get("attributes") or {}},
            "roles": sc.roles, "is_admin": sc.is_admin, "version": sc.version}
    if sc.is_admin:
        return {**base, "personas": [{"id": k, "name": v} for k, v in sorted(names.items())],
                "skills": sorted(k["name"] for k in _skills()), "tools": list(personas.ALL_TOOLS),
                "documents": list(permissions.DOC_CLASSES),
                "tables": [{"table": t, "access": "all rows", "filters": ["All rows"], "columns": cols[t], "all_columns": True,
                            "masked": []} for t in sorted(cols)], "hidden_tables": 0}
    visible = set(sc.tables)
    tables = []
    for t in sorted(visible):
        allowed = sc.tables[t]
        groups = sc.row_filters.get(t) or []
        tables.append({"table": t, "access": "filtered" if groups else "all rows",
                       "filters": _filter_words(groups, visible) if groups else ["All rows"],
                       "columns": [c for c in cols.get(t, []) if allowed is None or c in allowed], "all_columns": allowed is None,
                       "masked": sorted(sc.masks.get(t, set()))})
    return {**base, "personas": [{"id": p, "name": names.get(p, p)} for p in sorted(sc.personas) if p in names],
            "skills": sorted(sc.skills), "tools": sorted(sc.tools), "documents": sorted(sc.doc_classes),
            "tables": tables, "hidden_tables": len(set(cols) - visible)}
