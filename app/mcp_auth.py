"""Per-user tokens for /mcp: every MCP call runs as a real Insight Hub user.

Token format: "ih_" + 40 url-safe random chars, shown ONCE at creation; only its SHA-256 is stored (table mcp_token).
McpAuthASGI wraps FastMCP's /mcp route (pure ASGI, so the principal is set in the same task that runs the tools):
    Authorization: Bearer <ih_ token | login JWT access token>   (or ?token=<ih_ token> for clients without headers)
    -> 401 {"error": ...} + WWW-Authenticate: Bearer   when missing / invalid / expired / revoked / user disabled
    -> 429 {"error": ...}                               over MCP_RATE_PER_MIN calls per token per minute
    -> guard.current_principal = Principal(user)        for the duration of the request; mcp_server tools call
                                                        guard.call(..., check_tool=True): same role, tool and data checks
                                                        as the chat. Admin bypass only when the TOKEN's user is admin.
MCP_ALLOW_ANONYMOUS=1 (local dev only, default off): requests WITHOUT a token run as guard.service_principal().
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import auth, config, db, guard

PREFIX = "ih_"
LAST_USED_EVERY_S = 60  # throttle last_used_at writes
MAX_ACTIVE_PER_USER = 20


def _sha(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _aware(d):
    return None if d is None else (d if d.tzinfo else d.replace(tzinfo=timezone.utc))


def _iso(d) -> str | None:
    d = _aware(d)
    return d.isoformat() if d else None


def _status(t: db.McpToken) -> str:
    if t.revoked_at is not None:
        return "revoked"
    exp = _aware(t.expires_at)
    return "expired" if exp and exp <= db.utcnow() else "active"


def _view(t: db.McpToken, email: str | None = None) -> dict:
    out = {"id": t.id, "name": t.name, "token_prefix": t.token_prefix, "created_at": _iso(t.created_at),
           "last_used_at": _iso(t.last_used_at), "expires_at": _iso(t.expires_at), "revoked_at": _iso(t.revoked_at),
           "status": _status(t)}
    if email is not None:
        out.update(user_id=t.user_id, user_email=email)
    return out


# ---- authentication ------------------------------------------------------------------------------------------
class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


_hits: dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _rate_limit(key: str) -> None:
    now = time.monotonic()
    with _hits_lock:
        w = _hits[key]
        while w and now - w[0] > 60:
            w.popleft()
        if len(w) >= config.MCP_RATE_PER_MIN:
            raise AuthError(429, f"rate limit: at most {config.MCP_RATE_PER_MIN} MCP calls per minute per token")
        w.append(now)


def _principal_for_user(s, user_id: str) -> guard.Principal:
    u = s.get(db.User, user_id)
    if not u or not u.is_active:
        raise AuthError(401, "user disabled")
    roles = list(s.execute(select(db.UserRole.role).where(db.UserRole.user_id == u.id)).scalars())
    return guard.Principal(u.id, roles, dict(u.attributes or {}))


def authenticate(authorization: str | None, query_token: str | None = None) -> guard.Principal:
    """Bearer token -> Principal (roles/attributes fresh from the DB). Raises AuthError (401/429)."""
    raw = ""
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    elif query_token:
        raw = query_token.strip()
    if not raw:
        if config.MCP_ALLOW_ANONYMOUS:  # local dev only
            return guard.service_principal()
        raise AuthError(401, "missing bearer token: create one on the My access page")
    if raw.startswith(PREFIX):
        with db.session() as s:
            t = s.execute(select(db.McpToken).where(db.McpToken.token_hash == _sha(raw))).scalar_one_or_none()
            if t is None:
                raise AuthError(401, "invalid token")
            st = _status(t)
            if st != "active":
                raise AuthError(401, f"token {st}")
            p = _principal_for_user(s, t.user_id)
            last = _aware(t.last_used_at)
            if last is None or (db.utcnow() - last).total_seconds() > LAST_USED_EVERY_S:
                t.last_used_at = db.utcnow()
                s.commit()
            key = f"t:{t.id}"
    else:  # a normal login access token (short-lived JWT)
        try:
            claims = jwt.decode(raw, auth.JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "exp", "type"]})
            if claims.get("type") != "access":
                raise jwt.InvalidTokenError()
        except jwt.InvalidTokenError:
            raise AuthError(401, "invalid token") from None
        with db.session() as s:
            p = _principal_for_user(s, str(claims["sub"]))
        key = f"u:{p.user_id}"
    _rate_limit(key)
    return p


class McpAuthASGI:
    """Wraps the /mcp ASGI app. The contextvar is set here and the MCP app runs in this same task, so every tool
    (sync tools run inline on this task; stateless server tasks are spawned from it and copy its context) sees it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope)
        try:
            p = await asyncio.to_thread(authenticate, req.headers.get("authorization"), req.query_params.get("token"))
        except AuthError as e:
            headers = {"WWW-Authenticate": 'Bearer realm="insight-hub"' + ('' if e.status == 429 else ', error="invalid_token"')}
            if e.status == 429:
                headers["Retry-After"] = "60"
            return await JSONResponse({"error": e.message}, status_code=e.status, headers=headers)(scope, receive, send)
        except Exception as e:  # policy DB down etc.: fail closed
            print(f"mcp auth: error ({type(e).__name__})", flush=True)
            return await JSONResponse({"error": "authentication unavailable"}, status_code=503)(scope, receive, send)
        tok = guard.current_principal.set(p)
        try:
            await self.app(scope, receive, send)
        finally:
            guard.current_principal.reset(tok)


# ---- token management APIs -----------------------------------------------------------------------------------
me = APIRouter(prefix="/api/me/mcp-tokens", tags=["mcp-tokens"])
admin = APIRouter(prefix="/api/admin/mcp-tokens", tags=["mcp-tokens"], dependencies=[Depends(auth.require_admin)])


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)  # None = never expires


@me.post("", status_code=201)
def create_token(body: TokenIn, user: dict = Depends(auth.current_user)):
    raw = PREFIX + secrets.token_urlsafe(30)  # 30 bytes -> 40 url-safe chars
    with db.session() as s:
        active = [t for t in s.execute(select(db.McpToken).where(db.McpToken.user_id == user["id"])).scalars() if _status(t) == "active"]
        if len(active) >= MAX_ACTIVE_PER_USER:
            raise HTTPException(400, f"at most {MAX_ACTIVE_PER_USER} active tokens; revoke one first")
        t = db.McpToken(user_id=user["id"], name=body.name.strip(), token_prefix=raw[:8], token_hash=_sha(raw),
                        expires_at=(db.utcnow() + timedelta(days=body.expires_in_days)) if body.expires_in_days else None)
        s.add(t)
        s.commit()
        out = _view(t)
    db.audit("MCP_TOKEN_CREATED", user["id"], user["roles"], f"mcp_token:{t.id}", name=t.name, prefix=t.token_prefix,
             expires_at=out["expires_at"])
    return {**out, "token": raw, "warning": "Copy this token now: it is shown only once and cannot be recovered."}


@me.get("")
def list_my_tokens(user: dict = Depends(auth.current_user)):
    with db.session() as s:
        rows = s.execute(select(db.McpToken).where(db.McpToken.user_id == user["id"]).order_by(db.McpToken.created_at.desc())).scalars()
        return [_view(t) for t in rows]


def _revoke(token_id: str, actor: dict, owner_only: bool) -> dict:
    with db.session() as s:
        t = s.get(db.McpToken, token_id)
        if t is None or (owner_only and t.user_id != actor["id"]):
            raise HTTPException(404, "not found")  # never reveal another user's token
        if t.revoked_at is None:
            t.revoked_at = db.utcnow()
            s.commit()
            db.audit("MCP_TOKEN_REVOKED", actor["id"], actor["roles"], f"mcp_token:{t.id}", owner=t.user_id,
                     prefix=t.token_prefix, by_admin=not owner_only)
        return _view(t)


@me.delete("/{token_id}")
def revoke_my_token(token_id: str, user: dict = Depends(auth.current_user)):
    return _revoke(token_id, user, owner_only=True)


@admin.get("")
def list_all_tokens():
    with db.session() as s:
        emails = dict(s.execute(select(db.User.id, db.User.email)).all())
        rows = s.execute(select(db.McpToken).order_by(db.McpToken.created_at.desc())).scalars()
        return [_view(t, emails.get(t.user_id, "")) for t in rows]


@admin.delete("/{token_id}")
def admin_revoke_token(token_id: str, actor: dict = Depends(auth.current_user)):
    return _revoke(token_id, actor, owner_only=False)
