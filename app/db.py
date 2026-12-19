"""App database (users, roles, data policies, audit) in data/app.db, separate from the demo data in demo.db.

SQLAlchemy 2 (sync, SQLite). Adapted from caregraph/backend/app/models (kept deliberately small).

Data-driven RBAC lives in rows, not code:
  role_personas   role -> persona ids the role may pick
  table_grants    role -> table (+ optional column allow-list) the role may query
  row_policies    role|user -> table.column IN (values | $user.<attr>)  [optionally via another table's key]
  column_masks    role -> table.column whose values are masked before the LLM sees them
  doc_classes     PDF -> classification (public / internal / confidential) + department
  doc_access      role -> classification the role may read
Any write to an access-affecting row bumps data_access_version in the same transaction, so every scope cache
keyed on the version goes stale immediately (no restart).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, event, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class AccessAffecting:
    """Mixin: inserting/updating/deleting one of these rows bumps data_access_version."""


class User(AccessAffecting, Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # e.g. {"region": "East"}
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Role(AccessAffecting, Base):
    __tablename__ = "roles"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    description: Mapped[str] = mapped_column(String(300), default="")


class UserRole(AccessAffecting, Base):
    __tablename__ = "user_roles"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), primary_key=True)


class RolePersona(AccessAffecting, Base):
    __tablename__ = "role_personas"
    __table_args__ = (UniqueConstraint("role", "persona"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), index=True)
    persona: Mapped[str] = mapped_column(String(50))


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TableGrant(AccessAffecting, Base):
    __tablename__ = "table_grants"
    __table_args__ = (UniqueConstraint("role", "table_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), index=True)
    table_name: Mapped[str] = mapped_column(String(64))
    columns: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)  # None = all columns


class RowPolicy(AccessAffecting, Base):
    """subject (role or user) sees only rows where table.column IN values.
    values may hold literals or '$user.<attr>' (resolved from the user record; missing attr -> matches nothing).
    via_table/via_column: the column is a key into another table, filtered by THAT table's policies
    (e.g. support_tickets.customer_id via customers.customer_id)."""

    __tablename__ = "row_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject_type: Mapped[str] = mapped_column(String(10), default="role")  # role | user
    subject: Mapped[str] = mapped_column(String(255), index=True)  # role name or user id
    table_name: Mapped[str] = mapped_column(String(64))
    column_name: Mapped[str] = mapped_column(String(64))
    allowed_values: Mapped[list[Any]] = mapped_column(JSON, default=list)
    via_table: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    via_column: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class ColumnMask(AccessAffecting, Base):
    __tablename__ = "column_masks"
    __table_args__ = (UniqueConstraint("role", "table_name", "column_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), index=True)
    table_name: Mapped[str] = mapped_column(String(64))
    column_name: Mapped[str] = mapped_column(String(64))


class DocClass(AccessAffecting, Base):
    __tablename__ = "doc_classes"
    doc: Mapped[str] = mapped_column(String(200), primary_key=True)
    classification: Mapped[str] = mapped_column(String(20))  # public | internal | confidential
    department: Mapped[str] = mapped_column(String(50), default="")


class DocAccess(AccessAffecting, Base):
    __tablename__ = "doc_access"
    __table_args__ = (UniqueConstraint("role", "classification"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), index=True)
    classification: Mapped[str] = mapped_column(String(20))


class DataAccessVersion(Base):
    __tablename__ = "data_access_version"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Permission(AccessAffecting, Base):
    """A named, typed grant (SmartHub role_table.permissions + role_<resource> links, flattened into one catalog).

    type      persona | skill | tool | table | column | row_filter | mask | document | custom
    resource  persona id / skill name / tool name / table name / doc classification / custom key
    config    column: {"column"}; mask: {"column"}; row_filter: {"column", "values"} or {"column", "via_table", "via_column"}
    key       unique, derived from type+resource+config (e.g. "table:orders", "mask:customers.name").
    Granting = a role_permissions row; a disabled permission grants nothing. Deny by default."""

    __tablename__ = "permissions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    type: Mapped[str] = mapped_column(String(20), index=True)
    resource: Mapped[str] = mapped_column(String(200))
    config: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    description: Mapped[str] = mapped_column(String(500), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RolePermission(AccessAffecting, Base):
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role", "permission_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(ForeignKey("roles.name", ondelete="CASCADE"), index=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppMeta(Base):
    """Small key/value table for one-time migrations (e.g. permissions_migrated)."""

    __tablename__ = "app_meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), default="")


class Conversation(Base):
    """A chat thread owned by one user. Its LangGraph checkpoint thread is "{user_id}:{id}" (data/checkpoints.sqlite)."""

    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    persona: Mapped[str] = mapped_column(String(50), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Message(Base):
    """One rendered chat message. meta holds what the UI shows: steps, sources, persona, model, provider, trace_id, error."""

    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class McpToken(Base):
    """Personal access token for /mcp (Claude Code plugin). Only the SHA-256 of the raw token is stored; the raw
    value is shown once at creation. Every MCP call made with it runs as user_id (roles re-read per request)."""

    __tablename__ = "mcp_token"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    token_prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class WriteOnceViolation(RuntimeError):
    pass


class AuditEvent(Base):
    """Write-once (SmartHub data_access_audit pattern): ORM updates/deletes are refused."""

    __tablename__ = "audit_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)  # ALLOW | DENY | MASK | LOGIN_* | POLICY_* ...
    actor_user_id: Mapped[Optional[str]] = mapped_column(String(36), index=True, nullable=True)
    actor_roles: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    target: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


@event.listens_for(AuditEvent, "before_update")
def _refuse_update(_m, _c, target):  # noqa: ANN001
    raise WriteOnceViolation("audit_event is write-once")


@event.listens_for(AuditEvent, "before_delete")
def _refuse_delete(_m, _c, target):  # noqa: ANN001
    raise WriteOnceViolation("audit_event is write-once")


# ---- data_access_version bump (app-layer replacement for SmartHub's DB triggers) -----------------------
@event.listens_for(Session, "before_flush")
def _before_flush(session: Session, _ctx, _inst) -> None:  # noqa: ANN001
    if any(isinstance(o, AccessAffecting) for o in (*session.new, *session.dirty, *session.deleted)):
        session.info["_access_changed"] = True


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, _ctx) -> None:  # noqa: ANN001
    if session.info.pop("_access_changed", False):
        session.connection().execute(
            update(DataAccessVersion).where(DataAccessVersion.id == 1).values(version=DataAccessVersion.version + 1)
        )


# ---- engine ---------------------------------------------------------------------------------------------
APP_DB_PATH = os.getenv("APP_DB_PATH", "").strip() or str(config.DATA_DIR / "app.db")
_state: dict[str, Any] = {"engine": None, "factory": None}


def _factory() -> sessionmaker:
    if _state["factory"] is None:
        engine = create_engine(f"sqlite:///{APP_DB_PATH}", connect_args={"check_same_thread": False, "timeout": 10})

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _rec):  # noqa: ANN001
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        Base.metadata.create_all(engine)
        _state["engine"], _state["factory"] = engine, sessionmaker(engine, expire_on_commit=False)
        with _state["factory"]() as s:
            if s.get(DataAccessVersion, 1) is None:
                s.add(DataAccessVersion(id=1, version=1))
                s.commit()
        from . import seed  # roles, policies, demo users (idempotent)

        seed.run()
    return _state["factory"]


def session() -> Session:
    return _factory()()


def current_version(s: Session) -> int:
    return int(s.execute(select(DataAccessVersion.version).where(DataAccessVersion.id == 1)).scalar_one())


def audit(event_type: str, actor_user_id: str | None = None, roles: list[str] | None = None, target: str | None = None,
          trace_id: str | None = None, **details: Any) -> None:
    """Best effort: an audit failure is logged, never raised into the request."""
    try:
        with session() as s:
            s.add(AuditEvent(event_type=event_type, actor_user_id=actor_user_id, actor_roles=",".join(roles or []) or None,
                             target=target, trace_id=trace_id, details=details or None))
            s.commit()
    except Exception as e:  # pragma: no cover
        print(f"audit: write failed ({type(e).__name__})", flush=True)
