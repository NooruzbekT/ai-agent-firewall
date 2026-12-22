from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    balance_cents INTEGER NOT NULL,
    daily_limit_cents INTEGER NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id TEXT PRIMARY KEY,
    from_account TEXT NOT NULL REFERENCES accounts(id),
    to_account TEXT NOT NULL REFERENCES accounts(id),
    amount_cents INTEGER NOT NULL,
    memo TEXT,
    status TEXT NOT NULL,
    reversal_of TEXT REFERENCES transfers(id),
    created_at TEXT NOT NULL,
    day TEXT NOT NULL
);
"""

ACCOUNTS = [
    ("ACC-1001", "Operations", 5_000_000, 500_000),
    ("ACC-1002", "Payroll", 2_000_000, 500_000),
    ("ACC-1003", "Vendor Sandbox", 500_000, 200_000),
    ("ACC-9999", "External", 0, 0),
]


def seed(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]:
        return
    conn.executemany(
        "INSERT INTO accounts (id, name, balance_cents, daily_limit_cents, status) "
        "VALUES (?, ?, ?, ?, 'open')",
        ACCOUNTS,
    )


def clear(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM transfers")
    conn.execute("DELETE FROM accounts")
