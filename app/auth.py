"""Users, JWT auth and admin APIs (adapted from caregraph/backend/app/services/{security,auth}.py).

Access tokens carry identity only (sub); roles/admin are always re-read from the DB.
Refresh tokens are random, stored as sha256, rotated on every use; reusing a rotated token revokes them all.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, select

from . import db, permissions

JWT_SECRET = os.getenv("JWT_SECRET", "").strip()
if not JWT_SECRET:
    JWT_SECRET = secrets.token_urlsafe(48)
    print("auth: JWT_SECRET not set; using a random per-process secret (tokens end at restart)", flush=True)
ACCESS_MINUTES = int(os.getenv("ACCESS_TOKEN_MINUTES", "30"))
REFRESH_DAYS = int(os.getenv("REFRESH_TOKEN_DAYS", "7"))
MIN_PASSWORD = 8


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_password(pw: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), h.encode())
    except ValueError:
        return False


_DUMMY = hash_password(secrets.token_urlsafe(8))  # equal timing for unknown emails


def _sha(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _issue(s, user: db.User) -> dict:
    now = db.utcnow()
    access = jwt.encode({"sub": user.id, "type": "access", "iat": int(now.timestamp()),
                         "exp": int((now + timedelta(minutes=ACCESS_MINUTES)).timestamp())}, JWT_SECRET, algorithm="HS256")
    raw = secrets.token_urlsafe(48)
    s.add(db.RefreshToken(user_id=user.id, token_hash=_sha(raw), expires_at=now + timedelta(days=REFRESH_DAYS)))
    return {"access_token": access, "refresh_token": raw, "token_type": "bearer", "expires_in": ACCESS_MINUTES * 60}


def user_context(user_id: str) -> dict | None:
    """Identity + roles + attributes, fresh from the DB."""
    with db.session() as s:
        u = s.get(db.User, user_id)
        if not u or not u.is_active:
            return None
        roles = list(s.execute(select(db.UserRole.role).where(db.UserRole.user_id == u.id)).scalars())
        personas = sorted(permissions.role_grants(s, roles)["personas"])  # persona permissions, fresh per request
        if "admin" in roles:
            from .personas import load_personas

            personas = sorted(set(personas) | {p["id"] for p in load_personas()})
        return {"id": u.id, "email": u.email, "full_name": u.full_name, "attributes": u.attributes or {},
                "roles": roles, "personas": personas, "is_admin": "admin" in roles}


def current_user(request: Request) -> dict:
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        raise HTTPException(401, "login required")
    try:
        p = jwt.decode(h[7:], JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "exp", "type"]})
        if p.get("type") != "access":
            raise jwt.InvalidTokenError()
    except jwt.InvalidTokenError:
        raise HTTPException(401, "invalid or expired token")
    ctx = user_context(str(p["sub"]))
    if not ctx:
        raise HTTPException(401, "user inactive")
    return ctx


def require_admin(user: dict = Depends(current_user)) -> dict:
    if not user["is_admin"]:
        raise HTTPException(403, "admin only")
    return user


# ---- auth endpoints --------------------------------------------------------------------------------------
router = APIRouter(prefix="/api/auth", tags=["auth"])
_fails: dict[str, deque] = defaultdict(deque)


class RegisterBody(BaseModel):
    email: str
    password: str
    full_name: str = ""


class LoginBody(BaseModel):
    email: str
    password: str


class RefreshBody(BaseModel):
    refresh_token: str


@router.post("/register", status_code=201)
def register(body: RegisterBody):
    email = body.email.strip().lower()
    if "@" not in email or len(body.password) < MIN_PASSWORD:
        raise HTTPException(400, f"valid email and a password of at least {MIN_PASSWORD} characters required")
    with db.session() as s:
        if s.execute(select(db.User).where(db.User.email == email)).scalar_one_or_none():
            raise HTTPException(409, "email already registered")
        u = db.User(email=email, full_name=body.full_name, password_hash=hash_password(body.password), attributes={})
        s.add(u)
        s.flush()
        s.add(db.UserRole(user_id=u.id, role="viewer"))  # least privilege until an admin assigns a role
        s.commit()
    db.audit("USER_REGISTERED", u.id, ["viewer"])
    return {"id": u.id, "email": email, "roles": ["viewer"]}


@router.post("/login")
def login(body: LoginBody, request: Request):
    email = body.email.strip().lower()
    key, now = f"{email}|{request.client.host if request.client else '?'}", time.monotonic()
    w = _fails[key]
    while w and now - w[0] > 300:
        w.popleft()
    if len(w) >= 5:
        raise HTTPException(429, "too many failed logins; try again in a few minutes")
    with db.session() as s:
        u = s.execute(select(db.User).where(db.User.email == email)).scalar_one_or_none()
        ok = verify_password(body.password, u.password_hash) if u else verify_password(body.password, _DUMMY) and False
        if not ok or not u.is_active:
            w.append(now)
            db.audit("LOGIN_FAILED", u.id if u else None)
            raise HTTPException(401, "invalid email or password")
        tokens = _issue(s, u)
        s.commit()
    db.audit("LOGIN_SUCCEEDED", u.id)
    return tokens


@router.post("/refresh")
def refresh(body: RefreshBody):
    with db.session() as s:
        rt = s.execute(select(db.RefreshToken).where(db.RefreshToken.token_hash == _sha(body.refresh_token))).scalar_one_or_none()
        if rt is None:
            raise HTTPException(401, "invalid refresh token")
        if rt.revoked_at is not None:  # reuse of a rotated token: revoke the whole family
            for t in s.execute(select(db.RefreshToken).where(db.RefreshToken.user_id == rt.user_id)).scalars():
                t.revoked_at = t.revoked_at or db.utcnow()
            s.commit()
            raise HTTPException(401, "refresh token reused; please log in again")
        exp = rt.expires_at if rt.expires_at.tzinfo else rt.expires_at.replace(tzinfo=db.timezone.utc)
        if exp < db.utcnow():
            raise HTTPException(401, "refresh token expired")
        rt.revoked_at = db.utcnow()
        tokens = _issue(s, s.get(db.User, rt.user_id))
        s.commit()
    return tokens


@router.post("/logout")
def logout(body: RefreshBody):
    with db.session() as s:
        rt = s.execute(select(db.RefreshToken).where(db.RefreshToken.token_hash == _sha(body.refresh_token))).scalar_one_or_none()
        if rt and rt.revoked_at is None:
            rt.revoked_at = db.utcnow()
            s.commit()
            db.audit("LOGOUT", rt.user_id)
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


# ---- admin APIs (admin only) -----------------------------------------------------------------------------
admin = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

POLICY_KINDS: dict[str, Any] = {
    "role-personas": db.RolePersona, "tables": db.TableGrant, "rows": db.RowPolicy, "masks": db.ColumnMask,
    "docs": db.DocClass, "doc-access": db.DocAccess,
}


def _row(o) -> dict:
    return {c.name: getattr(o, c.name) for c in o.__table__.columns if c.name != "password_hash"}


@admin.get("/users")
def list_users():
    with db.session() as s:
        users = s.execute(select(db.User)).scalars().all()
        return [{**_row(u), "roles": list(s.execute(select(db.UserRole.role).where(db.UserRole.user_id == u.id)).scalars())} for u in users]


class RolesBody(BaseModel):
    roles: list[str]


@admin.put("/users/{user_id}/roles")
def set_roles(user_id: str, body: RolesBody, actor: dict = Depends(current_user)):
    with db.session() as s:
        if not s.get(db.User, user_id):
            raise HTTPException(404, "no such user")
        valid = set(s.execute(select(db.Role.name)).scalars())
        if not set(body.roles) <= valid:
            raise HTTPException(400, f"unknown role; valid: {sorted(valid)}")
        s.execute(delete(db.UserRole).where(db.UserRole.user_id == user_id))
        s.add_all(db.UserRole(user_id=user_id, role=r) for r in body.roles)
        s.info["_access_changed"] = True  # bulk delete bypasses the flush hook
        s.commit()
    db.audit("POLICY_CHANGED", actor["id"], actor["roles"], f"user:{user_id}", new_roles=body.roles)
    return {"user_id": user_id, "roles": body.roles}


@admin.put("/users/{user_id}/attributes")
def set_attributes(user_id: str, attributes: dict[str, Any], actor: dict = Depends(current_user)):
    with db.session() as s:
        u = s.get(db.User, user_id)
        if not u:
            raise HTTPException(404, "no such user")
        u.attributes = attributes
        s.commit()
    db.audit("POLICY_CHANGED", actor["id"], actor["roles"], f"user:{user_id}", attributes=list(attributes))
    return {"user_id": user_id, "attributes": attributes}


@admin.get("/roles")
def list_roles():
    with db.session() as s:
        return [_row(r) for r in s.execute(select(db.Role)).scalars()]


@admin.get("/policies/{kind}")
def list_policies(kind: str):
    model = POLICY_KINDS.get(kind) or (_ for _ in ()).throw(HTTPException(404, "unknown policy kind"))
    with db.session() as s:
        return [_row(o) for o in s.execute(select(model)).scalars()]


@admin.post("/policies/{kind}", status_code=201)
def create_policy(kind: str, body: dict[str, Any], actor: dict = Depends(current_user)):
    model = POLICY_KINDS.get(kind)
    if not model:
        raise HTTPException(404, "unknown policy kind")
    cols = {c.name for c in model.__table__.columns} - {"id"}
    try:
        with db.session() as s:
            o = s.merge(model(**{k: v for k, v in body.items() if k in cols})) if kind == "docs" else model(**{k: v for k, v in body.items() if k in cols})
            s.add(o)
            s.commit()
            out = _row(o)
        permissions.mirror_legacy(kind, out, True, actor["email"])  # role grants live in permissions now
    except Exception as e:
        raise HTTPException(400, f"invalid policy: {type(e).__name__}")
    db.audit("POLICY_CHANGED", actor["id"], actor["roles"], f"{kind}", created=out)
    return out


@admin.delete("/policies/{kind}/{pid}")
def delete_policy(kind: str, pid: str, actor: dict = Depends(current_user)):
    model = POLICY_KINDS.get(kind)
    if not model:
        raise HTTPException(404, "unknown policy kind")
    with db.session() as s:
        o = s.get(model, pid if kind == "docs" else int(pid))
        if not o:
            raise HTTPException(404, "not found")
        row = _row(o)
        s.delete(o)
        s.commit()
    permissions.mirror_legacy(kind, row, False, actor["email"])
    db.audit("POLICY_CHANGED", actor["id"], actor["roles"], f"{kind}:{pid}", deleted=True)
    return {"ok": True}


@admin.get("/audit")
def audit_log(limit: int = 100, event_type: str | None = None, prefix: str | None = None):
    with db.session() as s:
        q = select(db.AuditEvent).order_by(db.AuditEvent.id.desc()).limit(max(1, min(limit, 1000)))
        if event_type:
            q = q.where(db.AuditEvent.event_type == event_type)
        if prefix:
            q = q.where(db.AuditEvent.event_type.startswith(prefix))
        return [_row(e) for e in s.execute(q).scalars()]
