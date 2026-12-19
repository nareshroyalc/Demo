"""Dynamic permissions: one typed catalog (permissions) + role links (role_permissions), read from the DB per request.

Adapted from SmartHub's RBAC (role_table.permissions + role_lob/role_persona/role_data_source link tables, flattened
per user): here every grant (persona, skill, tool, table, column, row filter, mask, document class, custom) is a row
in `permissions`, and a role holds it through `role_permissions`. Unlike SmartHub, nothing is baked into the JWT: the
guard resolves grants from the DB on each request (cached on data_access_version, bumped by every write), so an
attach/detach takes effect for logged-in users immediately. Deny by default: no attached, enabled permission = no access.

This module only depends on db + personas (no FastAPI) so seed/auth/guard can all use it.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from . import db, personas

TYPES = ("persona", "skill", "tool", "table", "column", "row_filter", "mask", "document", "custom")
DATA_TYPES = ("table", "column", "row_filter", "mask")
DOC_CLASSES = ("public", "internal", "confidential")


def build_key(ptype: str, resource: str, config: dict | None) -> str:
    c = config or {}
    if ptype in ("column", "mask"):
        return f"{ptype}:{resource}.{c.get('column')}"
    if ptype == "row_filter":
        tail = f"via {c.get('via_table')}.{c.get('via_column')}" if c.get("via_table") else "in " + json.dumps(c.get("values") or [])
        return f"row_filter:{resource}.{c.get('column')} {tail}"
    return f"{ptype}:{resource}"


def to_dict(p: db.Permission, roles: list[str] | None = None) -> dict:
    d = {"id": p.id, "key": p.key, "type": p.type, "resource": p.resource, "config": p.config or {}, "description": p.description,
         "enabled": p.enabled, "created_by": p.created_by, "created_at": p.created_at, "updated_at": p.updated_at}
    if roles is not None:
        d["roles"] = roles
    return d


# ---------------------------------------------------------------------------------------------- resolver
def role_grants(s, roles: list[str]) -> dict[str, Any]:
    """Everything the given roles hold through ENABLED permissions, in the shapes guard.resolve() consumes."""
    out: dict[str, Any] = {"personas": set(), "skills": set(), "tools": set(), "custom": set(), "doc_classes": set(),
                           "tables": [], "row_filters": [], "masks": []}
    if not roles:
        return out
    rows = s.execute(
        select(db.Permission, db.RolePermission.role)
        .join(db.RolePermission, db.RolePermission.permission_id == db.Permission.id)
        .where(db.RolePermission.role.in_(roles), db.Permission.enabled.is_(True))
    ).all()
    for p, role in rows:
        c = p.config or {}
        if p.type in ("persona", "skill", "tool", "custom"):
            out[p.type + "s" if p.type != "custom" else "custom"].add(p.resource)
        elif p.type == "document":
            out["doc_classes"].add(p.resource)
        elif p.type == "table":
            out["tables"].append(SimpleNamespace(role=role, table_name=p.resource, columns=None))
        elif p.type == "column":
            out["tables"].append(SimpleNamespace(role=role, table_name=p.resource, columns=[c.get("column")]))
        elif p.type == "row_filter":
            out["row_filters"].append(SimpleNamespace(
                subject_type="role", subject=role, table_name=p.resource, column_name=c.get("column"),
                allowed_values=c.get("values") or [], via_table=c.get("via_table"), via_column=c.get("via_column")))
        elif p.type == "mask":
            out["masks"].append(SimpleNamespace(role=role, table_name=p.resource, column_name=c.get("column")))
    return out


# ---------------------------------------------------------------------------------------------- writes
def ensure(s, ptype: str, resource: str, config: dict | None = None, description: str = "", actor: str | None = None) -> db.Permission:
    key = build_key(ptype, resource, config)
    p = s.execute(select(db.Permission).where(db.Permission.key == key)).scalar_one_or_none()
    if p is None:
        p = db.Permission(key=key, type=ptype, resource=resource, config=config or None, description=description,
                          enabled=True, created_by=actor)
        s.add(p)
        s.flush()
    return p


def attach(s, role: str, perm: db.Permission, actor: str | None = None) -> bool:
    """True if a new link was created."""
    q = select(db.RolePermission).where(db.RolePermission.role == role, db.RolePermission.permission_id == perm.id)
    if s.execute(q).scalar_one_or_none():
        return False
    s.add(db.RolePermission(role=role, permission_id=perm.id, created_by=actor))
    s.flush()
    return True


def detach(s, role: str, perm_id: int) -> bool:
    link = s.execute(select(db.RolePermission).where(db.RolePermission.role == role,
                                                     db.RolePermission.permission_id == perm_id)).scalar_one_or_none()
    if link is None:
        return False
    s.delete(link)
    s.flush()
    return True


# ---------------------------------------------------------------------------------------------- legacy policy rows
def legacy_specs(kind: str, row: dict) -> list[tuple[str, str, str, dict | None]]:
    """A row of the older per-kind policy tables -> [(role, type, resource, config)]. User-scoped row policies and
    doc classifications are not role grants and stay in their own tables."""
    if kind == "role-personas":
        return [(row["role"], "persona", row["persona"], None)]
    if kind == "tables":
        cols = row.get("columns")
        if cols:
            return [(row["role"], "column", row["table_name"], {"column": c}) for c in cols]
        return [(row["role"], "table", row["table_name"], None)]
    if kind == "rows" and row.get("subject_type", "role") == "role":
        cfg: dict[str, Any] = {"column": row["column_name"]}
        if row.get("via_table"):
            cfg.update(via_table=row["via_table"], via_column=row.get("via_column"))
        else:
            cfg["values"] = list(row.get("allowed_values") or [])
        return [(row["subject"], "row_filter", row["table_name"], cfg)]
    if kind == "masks":
        return [(row["role"], "mask", row["table_name"], {"column": row["column_name"]})]
    if kind == "doc-access":
        return [(row["role"], "document", row["classification"], None)]
    return []


def mirror_legacy(kind: str, row: dict, attach_it: bool, actor: str | None = None) -> None:
    """Keep the older /api/admin/policies/* endpoints working: they write through to permissions."""
    specs = legacy_specs(kind, row)
    if not specs:
        return
    with db.session() as s:
        for role, ptype, resource, cfg in specs:
            if attach_it:
                attach(s, role, ensure(s, ptype, resource, cfg, actor=actor), actor)
            else:
                p = s.execute(select(db.Permission).where(db.Permission.key == build_key(ptype, resource, cfg))).scalar_one_or_none()
                if p:
                    detach(s, role, p.id)
        s.commit()


_LEGACY_MODELS = {"role-personas": db.RolePersona, "tables": db.TableGrant, "rows": db.RowPolicy, "masks": db.ColumnMask,
                  "doc-access": db.DocAccess}


def migrate_legacy() -> bool:
    """One-time, idempotent: copy the static role -> persona/data policies into permission rows, and grant each role
    the tools and skills of the personas it may use (so the demo behaves exactly as before). Marked in app_meta, so
    later admin detaches are never re-attached on restart. Returns True if it ran."""
    with db.session() as s:
        if s.get(db.AppMeta, "permissions_migrated"):
            return False
        cols = lambda o: {c.name: getattr(o, c.name) for c in o.__table__.columns}  # noqa: E731
        for kind, model in _LEGACY_MODELS.items():
            for o in s.execute(select(model)).scalars():
                for role, ptype, resource, cfg in legacy_specs(kind, cols(o)):
                    attach(s, role, ensure(s, ptype, resource, cfg, description="migrated from " + kind, actor="seed"), "seed")
        by_id = {p["id"]: p for p in personas.load_personas()}
        for rp in s.execute(select(db.RolePersona)).scalars():
            p = by_id.get(rp.persona)
            for t in (p or {}).get("tools", []):
                attach(s, rp.role, ensure(s, "tool", t, description=f"Use the {t} tool", actor="seed"), "seed")
            for k in (p or {}).get("skills", []):
                attach(s, rp.role, ensure(s, "skill", k, description=f"Use the {k} skill", actor="seed"), "seed")
        s.add(db.AppMeta(key="permissions_migrated", value="1"))
        s.commit()
    db.audit("PERMISSIONS_MIGRATED", None, None, "permissions")
    return True
