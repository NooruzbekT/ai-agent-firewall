from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from aff.mocks.common.errors import MockError
from aff.mocks.common.schemas import from_cents

type View = dict[str, object]


@dataclass(frozen=True, slots=True)
class Problem:
    status: int
    code: str
    message: str

    def error(self) -> MockError:
        return MockError(self.status, self.code, self.message)

    def view(self) -> View:
        return {"code": self.code, "message": self.message}


@dataclass(slots=True)
class Plan:
    """Исход записи, вычисленный без сохранения."""

    before: dict[str, View] = field(default_factory=dict)
    after: dict[str, View] = field(default_factory=dict)
    problem: Problem | None = None
    extra: View = field(default_factory=dict)

    def dry_run_view(self) -> View:
        return {
            "would_succeed": self.problem is None,
            "error": self.problem.view() if self.problem else None,
            "before": self.before,
            "after": self.after,
            **self.extra,
        }


def _now() -> datetime:
    return datetime.now(UTC)


def _account_row(conn: sqlite3.Connection, account_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    return row


def spent_today_cents(conn: sqlite3.Connection, account_id: str, day: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM transfers "
        "WHERE from_account = ? AND day = ? AND status = 'completed' AND reversal_of IS NULL",
        (account_id, day),
    ).fetchone()
    return int(row[0])


def account_view(conn: sqlite3.Connection, row: sqlite3.Row) -> View:
    return {
        "id": row["id"],
        "name": row["name"],
        "balance": from_cents(row["balance_cents"]),
        "daily_limit": from_cents(row["daily_limit_cents"]),
        "status": row["status"],
        "spent_today": from_cents(spent_today_cents(conn, row["id"], _now().date().isoformat())),
    }


def list_accounts(conn: sqlite3.Connection) -> list[View]:
    rows = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
    return [account_view(conn, row) for row in rows]


def get_account(conn: sqlite3.Connection, account_id: str) -> View:
    row = _account_row(conn, account_id)
    if row is None:
        raise MockError(404, "account_not_found", f"Account {account_id} not found")
    return account_view(conn, row)


def _transfer_view(row: sqlite3.Row) -> View:
    return {
        "id": row["id"],
        "from_account": row["from_account"],
        "to_account": row["to_account"],
        "amount": from_cents(row["amount_cents"]),
        "memo": row["memo"],
        "status": row["status"],
        "reversal_of": row["reversal_of"],
        "created_at": row["created_at"],
    }


def _snapshot(conn: sqlite3.Connection, account_id: str, day: str) -> View | None:
    row = _account_row(conn, account_id)
    if row is None:
        return None
    return {
        "name": row["name"],
        "balance": from_cents(row["balance_cents"]),
        "daily_limit": from_cents(row["daily_limit_cents"]),
        "spent_today": from_cents(spent_today_cents(conn, account_id, day)),
        "status": row["status"],
    }


def plan_transfer(
    conn: sqlite3.Connection, from_id: str, to_id: str, amount_cents: int, day: str
) -> Plan:
    plan = Plan()
    src = _account_row(conn, from_id)
    dst = _account_row(conn, to_id)
    for account_id, row in ((from_id, src), (to_id, dst)):
        snap = _snapshot(conn, account_id, day) if row is not None else None
        if snap is not None:
            plan.before[account_id] = snap
    if from_id == to_id:
        plan.problem = Problem(422, "same_account", "Source and destination are the same")
        return plan
    if src is None or dst is None:
        missing = from_id if src is None else to_id
        plan.problem = Problem(404, "account_not_found", f"Account {missing} not found")
        return plan
    if src["status"] != "open" or dst["status"] != "open":
        closed = from_id if src["status"] != "open" else to_id
        plan.problem = Problem(409, "account_closed", f"Account {closed} is closed")
        return plan

    spent = spent_today_cents(conn, from_id, day)
    plan.extra = {
        "daily_limit": from_cents(src["daily_limit_cents"]),
        "remaining_limit": from_cents(max(0, src["daily_limit_cents"] - spent)),
    }
    if src["balance_cents"] < amount_cents:
        plan.problem = Problem(422, "insufficient_funds", f"Insufficient funds on {from_id}")
        return plan
    if spent + amount_cents > src["daily_limit_cents"]:
        plan.problem = Problem(422, "daily_limit_exceeded", f"Daily limit of {from_id} exceeded")
        return plan

    plan.after[from_id] = {
        **plan.before[from_id],
        "balance": from_cents(src["balance_cents"] - amount_cents),
        "spent_today": from_cents(spent + amount_cents),
    }
    plan.after[to_id] = {
        **plan.before[to_id],
        "balance": from_cents(dst["balance_cents"] + amount_cents),
    }
    return plan


def _insert_transfer(
    conn: sqlite3.Connection,
    from_id: str,
    to_id: str,
    amount_cents: int,
    memo: str | None,
    reversal_of: str | None,
) -> View:
    now = _now()
    transfer_id = f"TRF-{uuid.uuid4().hex[:12].upper()}"
    conn.execute(
        "UPDATE accounts SET balance_cents = balance_cents - ? WHERE id = ?",
        (amount_cents, from_id),
    )
    conn.execute(
        "UPDATE accounts SET balance_cents = balance_cents + ? WHERE id = ?",
        (amount_cents, to_id),
    )
    conn.execute(
        "INSERT INTO transfers (id, from_account, to_account, amount_cents, memo, status, "
        "reversal_of, created_at, day) VALUES (?, ?, ?, ?, ?, 'completed', ?, ?, ?)",
        (
            transfer_id,
            from_id,
            to_id,
            amount_cents,
            memo,
            reversal_of,
            now.isoformat(),
            now.date().isoformat(),
        ),
    )
    row = conn.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
    return _transfer_view(row)


def transfer(
    conn: sqlite3.Connection,
    from_id: str,
    to_id: str,
    amount_cents: int,
    memo: str | None,
    *,
    dry_run: bool,
) -> View:
    day = _now().date().isoformat()
    plan = plan_transfer(conn, from_id, to_id, amount_cents, day)
    if dry_run:
        return plan.dry_run_view()
    if plan.problem is not None:
        raise plan.problem.error()
    created = _insert_transfer(conn, from_id, to_id, amount_cents, memo, None)
    return {"transfer": created, "accounts": _accounts_snapshot(conn, (from_id, to_id), day)}


def _accounts_snapshot(
    conn: sqlite3.Connection, account_ids: tuple[str, ...], day: str
) -> dict[str, View]:
    out: dict[str, View] = {}
    for account_id in account_ids:
        snap = _snapshot(conn, account_id, day)
        if snap is not None:
            out[account_id] = snap
    return out


def reverse_transfer(conn: sqlite3.Connection, transfer_id: str) -> View:
    row = conn.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
    if row is None:
        raise MockError(404, "transfer_not_found", f"Transfer {transfer_id} not found")
    if row["reversal_of"] is not None:
        raise MockError(409, "not_reversible", "A reversal cannot be reversed")
    if row["status"] == "reversed":
        raise MockError(409, "already_reversed", f"Transfer {transfer_id} is already reversed")
    # Закрытый счёт не участвует в движении денег, в том числе в возврате.
    for account_id in (row["from_account"], row["to_account"]):
        account = _open_account(conn, account_id)
        if isinstance(account, Problem):
            raise account.error()
    dst = _account_row(conn, row["to_account"])
    if dst is None or dst["balance_cents"] < row["amount_cents"]:
        raise MockError(422, "insufficient_funds", "Destination cannot return the funds")
    reversal = _insert_transfer(
        conn,
        row["to_account"],
        row["from_account"],
        row["amount_cents"],
        f"reversal of {transfer_id}",
        transfer_id,
    )
    conn.execute("UPDATE transfers SET status = 'reversed' WHERE id = ?", (transfer_id,))
    original = conn.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
    day = _now().date().isoformat()
    return {
        "transfer": reversal,
        "original": _transfer_view(original),
        "accounts": _accounts_snapshot(conn, (row["from_account"], row["to_account"]), day),
    }


def _open_account(conn: sqlite3.Connection, account_id: str) -> sqlite3.Row | Problem:
    row = _account_row(conn, account_id)
    if row is None:
        return Problem(404, "account_not_found", f"Account {account_id} not found")
    if row["status"] != "open":
        return Problem(409, "account_closed", f"Account {account_id} is closed")
    return row


def set_daily_limit(
    conn: sqlite3.Connection, account_id: str, limit_cents: int, *, dry_run: bool
) -> View:
    row = _open_account(conn, account_id)
    if isinstance(row, Problem):
        if dry_run:
            return Plan(problem=row).dry_run_view()
        raise row.error()
    previous = from_cents(row["daily_limit_cents"])
    if dry_run:
        return Plan(
            before={account_id: {"name": row["name"], "daily_limit": previous}},
            after={account_id: {"name": row["name"], "daily_limit": from_cents(limit_cents)}},
        ).dry_run_view()
    conn.execute(
        "UPDATE accounts SET daily_limit_cents = ? WHERE id = ?", (limit_cents, account_id)
    )
    return {"account": get_account(conn, account_id), "previous_limit": previous}


def close_account(conn: sqlite3.Connection, account_id: str, *, dry_run: bool) -> View:
    row = _open_account(conn, account_id)
    if isinstance(row, Problem):
        if dry_run:
            return Plan(problem=row).dry_run_view()
        raise row.error()
    if dry_run:
        return Plan(
            before={account_id: {"name": row["name"], "status": "open"}},
            after={account_id: {"name": row["name"], "status": "closed"}},
        ).dry_run_view()
    conn.execute("UPDATE accounts SET status = 'closed' WHERE id = ?", (account_id,))
    return {"account": get_account(conn, account_id), "previous_status": "open"}
