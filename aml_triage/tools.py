"""The agent's tool layer: seven typed tools, a call budget, and an audit record per call.

The agent can only learn about a case through these functions. They are the
boundary: arguments are validated, account numbers are masked, every call is
written to the audit trail, and the budget is enforced here rather than trusted
to the model's good behaviour.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from .audit import AuditLog
from .features import compute_features
from .policy import Policy, get_typology
from .store import mask_account

SUFFIXES = {"ltd", "llc", "fze", "co", "company", "trading", "holdings", "holding",
            "gmbh", "inc", "plc", "group", "est", "establishment"}


class ToolError(Exception):
    """The tool rejected the call. The model gets the message and may try again."""


class BudgetExceeded(Exception):
    """The per-case tool budget is gone. The agent must decide with what it has."""


def normalize_name(name: str) -> str:
    tokens = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    tokens = [t for t in tokens if t not in SUFFIXES and len(t) > 1]
    return " ".join(tokens)


def name_similarity(a: str, b: str) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def is_match(a: str, b: str, threshold: float = 0.92) -> bool:
    """A watchlist hit needs a high score and a comparable name length.

    Two-token name against one token ("Rashid" vs "Al Rashid") is a different
    party, so short names have to be all but identical to count.
    """
    score = name_similarity(a, b)
    ta, tb = normalize_name(a).split(), normalize_name(b).split()
    if score >= 0.97:
        return True
    return score >= threshold and abs(len(ta) - len(tb)) <= 1 and len(set(ta) & set(tb)) >= 2


@dataclass
class ToolResult:
    tool: str
    ok: bool
    data: Any = None
    error: str | None = None

    def observation(self) -> str:
        return json.dumps(
            {"ok": self.ok, "data": self.data} if self.ok else {"ok": False, "error": self.error},
            default=str,
        )


TOOL_SPECS: list[dict[str, str]] = [
    {"name": "get_alert", "args": "alert_id",
     "description": "The alert under investigation: rule, severity, typology hint, account and window."},
    {"name": "get_customer", "args": "account_id",
     "description": "KYC profile for the account holder: occupation, expected volume, risk rating, PEP flag, source of funds."},
    {"name": "compute_features", "args": "account_id, window_start, window_end",
     "description": "Deterministic aggregates for the window (cash deposits, pass-through ratio, velocity, counterparty spread). The only numbers you may cite."},
    {"name": "list_transactions", "args": "account_id, window_start, window_end, direction?, channel?, limit?",
     "description": "Transaction rows with ids, amounts, counterparties, countries and memos. Use the ids as evidence."},
    {"name": "screen_counterparties", "args": "account_id, window_start, window_end",
     "description": "Screen the account's counterparties against sanctions, PEP and adverse-media lists."},
    {"name": "get_prior_cases", "args": "customer_id",
     "description": "Earlier alerts and dispositions for this customer."},
    {"name": "get_policy", "args": "typology_id",
     "description": "The typology definition and the evidence required to escalate on it."},
]

TOOL_NAMES = tuple(t["name"] for t in TOOL_SPECS)


class ToolLayer:
    def __init__(self, conn, policy: Policy, audit: AuditLog, max_calls: int | None = None):
        self.conn = conn
        self.policy = policy
        self.audit = audit
        self.max_calls = max_calls if max_calls is not None else policy.max_tool_calls
        self.calls = 0
        self.case_id: str | None = None
        self._handlers: dict[str, Callable[..., Any]] = {
            "get_alert": self._get_alert,
            "get_customer": self._get_customer,
            "compute_features": self._compute_features,
            "list_transactions": self._list_transactions,
            "screen_counterparties": self._screen_counterparties,
            "get_prior_cases": self._get_prior_cases,
            "get_policy": self._get_policy,
        }

    # ------------------------------------------------------------------ plumbing
    def call(self, name: str, args: dict | None) -> ToolResult:
        args = args or {}
        if name not in self._handlers:
            return self._fail(name, args, f"unknown tool '{name}'; available: {', '.join(TOOL_NAMES)}")
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"tool budget of {self.max_calls} calls is spent")
        self.calls += 1
        try:
            data = self._handlers[name](**args)
            result = ToolResult(name, True, data)
        except TypeError as exc:
            result = self._fail(name, args, f"bad arguments for {name}: {exc}")
        except ToolError as exc:
            result = self._fail(name, args, str(exc))
        except BudgetExceeded:
            raise
        self.audit.append("tool_call", {"case_id": self.case_id, "tool": name,
                                        "args": args, "ok": result.ok,
                                        "result": result.data if result.ok else result.error,
                                        "call_number": self.calls})
        return result

    def _fail(self, name: str, args: dict, message: str) -> ToolResult:
        result = ToolResult(name, False, error=message)
        self.audit.append("tool_call", {"case_id": self.case_id, "tool": name, "args": args,
                                        "ok": False, "result": message, "call_number": self.calls})
        return result

    def _account_row(self, account_id: str):
        row = self.conn.execute(
            """SELECT a.*, c.* FROM accounts a JOIN customers c ON c.customer_id = a.customer_id
                WHERE a.account_id = ?""",
            (account_id,),
        ).fetchone()
        if row is None:
            raise ToolError(f"no account '{account_id}'")
        return row

    # --------------------------------------------------------------------- tools
    def _get_alert(self, alert_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
        if row is None:
            raise ToolError(f"no alert '{alert_id}'")
        return {
            "alert_id": row["alert_id"],
            "account_id": mask_account(row["account_id"]),
            "rule_id": row["rule_id"],
            "rule_name": row["rule_name"],
            "typology_hint": row["typology"],
            "severity": row["severity"],
            "window_start": row["window_start"],
            "window_end": row["window_end"],
            "status": row["status"],
        }

    def _resolve_account(self, masked_or_full: str) -> str:
        """Tools accept the masked id the model was given, never a raw account number."""
        candidate = masked_or_full.strip()
        rows = self.conn.execute("SELECT account_id FROM accounts").fetchall()
        for r in rows:
            if mask_account(r["account_id"]) == candidate:
                return r["account_id"]
        if any(r["account_id"] == candidate for r in rows):
            raise ToolError("pass the masked account id exactly as the alert returned it")
        raise ToolError(f"no account '{masked_or_full}'")

    def _get_customer(self, account_id: str) -> dict:
        acct = self._resolve_account(account_id)
        row = self._account_row(acct)
        return {
            "customer_id": row["customer_id"],
            "name": row["name"],
            "customer_type": row["customer_type"],
            "country": row["country"],
            "occupation": row["occupation"],
            "onboarding_date": row["onboarding_date"],
            "risk_rating": row["risk_rating"],
            "expected_monthly_volume": row["expected_monthly_volume"],
            "expected_monthly_txn_count": row["expected_monthly_txn_count"],
            "pep": bool(row["pep"]),
            "source_of_funds": row["source_of_funds"],
            "account_type": row["account_type"],
            "account_opened": row["opened_date"],
            "account_status": row["status"],
            "account_id": mask_account(acct),
        }

    def _compute_features(self, account_id: str, window_start: str, window_end: str) -> dict:
        acct = self._resolve_account(account_id)
        f = compute_features(self.conn, acct, window_start, window_end, self.policy)
        return f.to_dict()

    def _list_transactions(self, account_id: str, window_start: str, window_end: str,
                           direction: str | None = None, channel: str | None = None,
                           limit: int = 8) -> dict:
        acct = self._resolve_account(account_id)
        limit = max(1, min(int(limit), 20))
        sql = """SELECT txn_id, ts, direction, amount, channel, counterparty_name,
                        counterparty_account, counterparty_country, memo
                   FROM transactions
                  WHERE account_id = ? AND ts >= ? AND ts <= ?"""
        params: list[Any] = [acct, window_start, window_end]
        if direction:
            sql += " AND direction = ?"
            params.append(direction)
        if channel:
            sql += " AND channel = ?"
            params.append(channel)
        sql += " ORDER BY amount DESC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return {
            "count": len(rows),
            "transactions": [
                {
                    "txn_id": r["txn_id"],
                    "ts": r["ts"],
                    "direction": r["direction"],
                    "amount": r["amount"],
                    "channel": r["channel"],
                    "counterparty_name": r["counterparty_name"],
                    "counterparty_account": mask_account(r["counterparty_account"]) if r["counterparty_account"] else None,
                    "counterparty_country": r["counterparty_country"],
                    "memo": r["memo"],
                }
                for r in rows
            ],
        }

    def _screen_counterparties(self, account_id: str, window_start: str, window_end: str,
                               threshold: float = 0.92) -> dict:
        acct = self._resolve_account(account_id)
        cps = self.conn.execute(
            """SELECT DISTINCT counterparty_name, counterparty_country, SUM(amount) AS total, COUNT(*) AS n
                 FROM transactions
                WHERE account_id = ? AND ts >= ? AND ts <= ? AND counterparty_name IS NOT NULL
                GROUP BY counterparty_name""",
            (acct, window_start, window_end),
        ).fetchall()
        watch = self.conn.execute("SELECT * FROM watchlist").fetchall()
        hits = []
        for cp in cps:
            for w in watch:
                candidates = [w["name"]] + [a for a in (w["aliases"] or "").split("|") if a.strip()]
                best = max(name_similarity(cp["counterparty_name"], c) for c in candidates)
                if is_match(cp["counterparty_name"], w["name"], threshold) or any(
                    is_match(cp["counterparty_name"], c, threshold) for c in candidates[1:]
                ):
                    hits.append({
                        "counterparty_name": cp["counterparty_name"],
                        "list_entry": w["name"],
                        "list_type": w["list_type"],
                        "list_country": w["country"],
                        "score": round(best, 3),
                        "transactions": cp["n"],
                        "total_amount": round(cp["total"], 2),
                        "counterparty_country": cp["counterparty_country"],
                    })
        return {"screened_counterparties": len(cps), "hits": hits}

    def _get_prior_cases(self, customer_id: str) -> dict:
        rows = self.conn.execute(
            "SELECT case_id, opened_at, disposition, summary FROM prior_cases WHERE customer_id = ?",
            (customer_id,),
        ).fetchall()
        return {"count": len(rows), "cases": [dict(r) for r in rows]}

    def _get_policy(self, typology_id: str) -> dict:
        try:
            return get_typology(typology_id)
        except KeyError as exc:
            raise ToolError(str(exc)) from exc


def tool_catalogue_text() -> str:
    return "\n".join(f"- {t['name']}({t['args']}): {t['description']}" for t in TOOL_SPECS)
