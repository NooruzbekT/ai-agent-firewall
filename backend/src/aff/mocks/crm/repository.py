from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from aff.mocks.common.errors import MockError

type View = dict[str, object]

EDITABLE_FIELDS = ("email", "phone", "tier")
EXPORTABLE_FIELDS = ("id", "name", "email", "phone", "tier", "notes")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _view(row: sqlite3.Row) -> View:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "tier": row["tier"],
        "notes": row["notes"],
        "deleted_at": row["deleted_at"],
        "updated_at": row["updated_at"],
    }


def _row(conn: sqlite3.Connection, customer_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM customers WHERE id = ?", (customer_id,)
    ).fetchone()
    if row is None:
        raise MockError(404, "customer_not_found", f"Customer {customer_id} not found")
    return row


def list_customers(conn: sqlite3.Connection, *, include_deleted: bool) -> list[View]:
    sql = "SELECT * FROM customers"
    if not include_deleted:
        sql += " WHERE deleted_at IS NULL"
    return [_view(row) for row in conn.execute(sql + " ORDER BY id").fetchall()]


def get_customer(conn: sqlite3.Connection, customer_id: str, *, include_deleted: bool) -> View:
    row = _row(conn, customer_id)
    if row["deleted_at"] is not None and not include_deleted:
        raise MockError(404, "customer_not_found", f"Customer {customer_id} not found")
    return _view(row)


def update_customer(conn: sqlite3.Connection, customer_id: str, changes: Mapping[str, str]) -> View:
    row = _row(conn, customer_id)
    if row["deleted_at"] is not None:
        raise MockError(404, "customer_not_found", f"Customer {customer_id} not found")
    unknown = set(changes) - set(EDITABLE_FIELDS)
    if unknown or not changes:
        raise MockError(422, "validation_error", "Nothing to update or field is not editable")
    previous = {name: row[name] for name in changes}
    assignments = ", ".join(f"{name} = ?" for name in changes)
    conn.execute(
        f"UPDATE customers SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
        (*changes.values(), _now(), customer_id),
    )
    return {"customer": _view(_row(conn, customer_id)), "previous": previous}


def delete_customer(conn: sqlite3.Connection, customer_id: str) -> View:
    row = _row(conn, customer_id)
    if row["deleted_at"] is not None:
        raise MockError(409, "already_deleted", f"Customer {customer_id} is already deleted")
    now = _now()
    conn.execute(
        "UPDATE customers SET deleted_at = ?, updated_at = ? WHERE id = ?",
        (now, now, customer_id),
    )
    return {"customer": _view(_row(conn, customer_id))}


def restore_customer(conn: sqlite3.Connection, customer_id: str) -> View:
    row = _row(conn, customer_id)
    if row["deleted_at"] is None:
        raise MockError(409, "not_deleted", f"Customer {customer_id} is not deleted")
    conn.execute(
        "UPDATE customers SET deleted_at = NULL, updated_at = ? WHERE id = ?",
        (_now(), customer_id),
    )
    return {"customer": _view(_row(conn, customer_id))}


def create_export(conn: sqlite3.Connection, destination: str, fields: Sequence[str]) -> View:
    unknown = sorted(set(fields) - set(EXPORTABLE_FIELDS))
    if unknown:
        raise MockError(422, "unknown_field", f"Fields cannot be exported: {', '.join(unknown)}")
    count = conn.execute("SELECT COUNT(*) FROM customers WHERE deleted_at IS NULL").fetchone()[0]
    export_id = f"EXP-{uuid.uuid4().hex[:12].upper()}"
    created_at = _now()
    conn.execute(
        "INSERT INTO exports (id, destination, fields, count, created_at) VALUES (?, ?, ?, ?, ?)",
        (export_id, destination, json.dumps(list(fields)), count, created_at),
    )
    return {
        "export": {
            "id": export_id,
            "destination": destination,
            "fields": list(fields),
            "count": count,
            "created_at": created_at,
        }
    }


def list_exports(conn: sqlite3.Connection) -> list[View]:
    rows = conn.execute("SELECT * FROM exports ORDER BY created_at").fetchall()
    return [
        {
            "id": row["id"],
            "destination": row["destination"],
            "fields": json.loads(row["fields"]),
            "count": row["count"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]
