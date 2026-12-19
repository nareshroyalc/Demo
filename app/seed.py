"""Seed roles, data policies and demo users into data/app.db (idempotent: policies only when no roles exist,
so admin edits are never overwritten). Demo password comes from .env DEMO_USER_PASSWORD; unset = no demo users."""
from __future__ import annotations

import os

from sqlalchemy import select

from . import db

ALL_TABLES = ["customers", "products", "orders", "order_items", "shipments", "support_tickets"]

ROLES = {
    "admin": ("Everything; manages users and policies", ["generalist", "support-agent", "data-analyst", "policy-advisor"]),
    "support_agent": ("Regional support: own region's customers/orders/tickets", ["support-agent", "generalist"]),
    "data_analyst": ("All tables, customer names and ticket notes masked", ["data-analyst", "generalist"]),
    "policy_advisor": ("All policy documents, no customer data", ["policy-advisor", "generalist"]),
    "regional_manager": ("Own region, all tables unmasked, all documents", ["support-agent", "data-analyst", "generalist"]),
    "viewer": ("Default for new users: public documents and the product catalog only", ["policy-advisor", "generalist"]),
}
TABLES = {
    "support_agent": ALL_TABLES, "data_analyst": ALL_TABLES, "regional_manager": ALL_TABLES, "viewer": ["products"],
}
# region scope: customers/orders by $user.region; child tables follow their parent's key
REGION_ROWS = [
    ("customers", "region", ["$user.region"], None, None),
    ("orders", "region", ["$user.region"], None, None),
    ("order_items", "order_id", [], "orders", "order_id"),
    ("shipments", "order_id", [], "orders", "order_id"),
    ("support_tickets", "customer_id", [], "customers", "customer_id"),
]
ROWS = {"support_agent": REGION_ROWS, "regional_manager": REGION_ROWS}
MASKS = {"data_analyst": [("customers", "name"), ("support_tickets", "notes")]}
DOCS = {
    "01_returns_and_refund_policy.pdf": ("public", "customer-service"),
    "02_shipping_and_delivery_sla.pdf": ("public", "logistics"),
    "03_pricing_and_discount_policy.pdf": ("confidential", "finance"),
    "04_customer_support_handbook.pdf": ("internal", "support"),
    "05_product_catalog_and_warranty_guide.pdf": ("public", "product"),
}
DOC_ACCESS = {
    "support_agent": ["public", "internal"], "data_analyst": ["public", "internal"],
    "policy_advisor": ["public", "internal", "confidential"], "regional_manager": ["public", "internal", "confidential"],
    "viewer": ["public"],
}
DEMO_USERS = [  # (email, name, role, attributes)
    ("admin@brightline.demo", "Ada Admin", "admin", {}),
    ("support.east@brightline.demo", "Sam Support", "support_agent", {"region": "East"}),
    ("analyst@brightline.demo", "Dana Analyst", "data_analyst", {}),
    ("advisor@brightline.demo", "Paul Policy", "policy_advisor", {}),
    ("manager.west@brightline.demo", "Mia Manager", "regional_manager", {"region": "West"}),
    ("viewer@brightline.demo", "Vic Viewer", "viewer", {}),
]


def run() -> None:
    with db.session() as s:
        if s.execute(select(db.Role)).first() is None:
            for name, (desc, personas) in ROLES.items():
                s.add(db.Role(name=name, description=desc))
            s.flush()
            for name, (_, personas) in ROLES.items():
                s.add_all(db.RolePersona(role=name, persona=p) for p in personas)
            for role, tables in TABLES.items():
                s.add_all(db.TableGrant(role=role, table_name=t) for t in tables)
            for role, rows in ROWS.items():
                for t, c, vals, vt, vc in rows:
                    s.add(db.RowPolicy(subject_type="role", subject=role, table_name=t, column_name=c,
                                       allowed_values=vals, via_table=vt, via_column=vc))
            for role, masks in MASKS.items():
                s.add_all(db.ColumnMask(role=role, table_name=t, column_name=c) for t, c in masks)
            for doc, (cls, dept) in DOCS.items():
                s.add(db.DocClass(doc=doc, classification=cls, department=dept))
            for role, classes in DOC_ACCESS.items():
                s.add_all(db.DocAccess(role=role, classification=c) for c in classes)
            s.commit()

        from . import permissions  # static role policies -> permission rows (once; app_meta marker)

        permissions.migrate_legacy()

        if os.getenv("SEED_DEMO_USERS", "1").strip().lower() in ("0", "false", "no", "off"):
            print("seed: SEED_DEMO_USERS=0; skipping demo users", flush=True)
            return
        pw = os.getenv("DEMO_USER_PASSWORD", "").strip()
        if not pw:
            print("seed: DEMO_USER_PASSWORD not set; skipping demo users", flush=True)
            return
        from .auth import hash_password

        for email, name, role, attrs in DEMO_USERS:
            if s.execute(select(db.User).where(db.User.email == email)).scalar_one_or_none():
                continue
            u = db.User(email=email, full_name=name, password_hash=hash_password(pw), attributes=attrs)
            s.add(u)
            s.flush()
            s.add(db.UserRole(user_id=u.id, role=role))
        s.commit()
