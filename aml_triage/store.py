"""SQLite store for the synthetic bank: schema, connection, and small helpers."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id            TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    customer_type          TEXT NOT NULL,      -- individual | business
    country                TEXT NOT NULL,
    occupation             TEXT NOT NULL,      -- job title or business sector
    onboarding_date        TEXT NOT NULL,      -- YYYY-MM-DD
    risk_rating            TEXT NOT NULL,      -- low | medium | high
    expected_monthly_volume REAL NOT NULL,
    expected_monthly_txn_count INTEGER NOT NULL,
    pep                    INTEGER NOT NULL DEFAULT 0,
    source_of_funds        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    account_type TEXT NOT NULL,                -- current | savings | business
    opened_date  TEXT NOT NULL,
    status       TEXT NOT NULL                 -- active | dormant | restricted
);

CREATE TABLE IF NOT EXISTS transactions (
    txn_id              TEXT PRIMARY KEY,
    account_id          TEXT NOT NULL REFERENCES accounts(account_id),
    ts                  TEXT NOT NULL,         -- YYYY-MM-DDTHH:MM:SS
    direction           TEXT NOT NULL,         -- in | out
    amount              REAL NOT NULL,
    currency            TEXT NOT NULL,
    channel             TEXT NOT NULL,         -- cash_deposit | cash_withdrawal | wire | ach | card | mobile_wallet
    counterparty_name   TEXT,
    counterparty_account TEXT,
    counterparty_country TEXT,
    memo                TEXT
);

CREATE TABLE IF NOT EXISTS watchlist (
    entry_id  TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    list_type TEXT NOT NULL,                   -- sanctions | pep | adverse_media
    country   TEXT,
    aliases   TEXT,                            -- pipe separated
    dob_year  INTEGER
);

CREATE TABLE IF NOT EXISTS prior_cases (
    case_id     TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    opened_at   TEXT NOT NULL,
    disposition TEXT NOT NULL,                 -- closed_no_action | sar_filed | edd_completed
    summary     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id     TEXT PRIMARY KEY,
    account_id   TEXT NOT NULL REFERENCES accounts(account_id),
    rule_id      TEXT NOT NULL,
    rule_name    TEXT NOT NULL,
    typology     TEXT NOT NULL,
    severity     TEXT NOT NULL,                -- high | medium
    window_start TEXT NOT NULL,
    window_end   TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open'
);

-- Ground truth for the evaluation harness only. The agent has no tool that reads it.
CREATE TABLE IF NOT EXISTS labels (
    alert_id      TEXT PRIMARY KEY,
    is_suspicious INTEGER NOT NULL,
    typology      TEXT NOT NULL,
    reason        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_txn_account_ts ON transactions(account_id, ts);
CREATE INDEX IF NOT EXISTS idx_alert_account  ON alerts(account_id);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open the database, creating the schema if it is not there yet."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def mask_account(account_id: str) -> str:
    """Account numbers are masked in every tool payload the model can see."""
    return f"****{account_id[-4:]}" if len(account_id) > 4 else "****"


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]
