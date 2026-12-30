"""ADK FunctionTools bound to one case.

Each function is a thin wrapper over the audited tool layer, so the budget, the
masking and the audit record stay in one place and ADK only sees the surface. The
docstrings are what ADK turns into the function declarations, so they are written
for a model to read.
"""
from __future__ import annotations

from typing import Any, Callable

from ..tools import BudgetExceeded, ToolLayer


def build_tools(layer: ToolLayer) -> list[Callable[..., Any]]:
    """Create the tool functions for one case, closed over that case's tool layer."""

    def _call(name: str, args: dict) -> dict:
        try:
            result = layer.call(name, args)
        except BudgetExceeded:
            return {"error": "tool budget is spent; submit the case file with what you have"}
        if not result.ok:
            return {"error": result.error}
        return result.data

    def get_alert(alert_id: str) -> dict:
        """Read the alert under investigation.

        Args:
            alert_id: the alert id, for example ALT0043-R-STRUCT-01.

        Returns:
            The rule that fired, severity, typology hint, masked account id and the window.
        """
        return _call("get_alert", {"alert_id": alert_id})

    def get_customer(account_id: str) -> dict:
        """Read the KYC profile of the account holder.

        Args:
            account_id: the masked account id exactly as the alert returned it.

        Returns:
            Occupation, customer type, expected monthly volume, risk rating, PEP flag,
            source of funds and account age.
        """
        return _call("get_customer", {"account_id": account_id})

    def compute_features(account_id: str, window_start: str, window_end: str) -> dict:
        """Compute the deterministic typology features for the alert window.

        Args:
            account_id: the masked account id.
            window_start: ISO timestamp, from the alert.
            window_end: ISO timestamp, from the alert.

        Returns:
            Cash deposit counts, near-threshold counts, pass-through ratio, residual ratio,
            velocity against the expected profile, counterparty spread, high-risk share,
            round-amount counts and the documented-outflow share. These are the only
            figures you may quote.
        """
        return _call("compute_features", {"account_id": account_id,
                                          "window_start": window_start,
                                          "window_end": window_end})

    def list_transactions(account_id: str, window_start: str, window_end: str,
                          direction: str = "", channel: str = "", limit: int = 8) -> dict:
        """List the largest transactions in the window, with the ids you cite as evidence.

        Args:
            account_id: the masked account id.
            window_start: ISO timestamp, from the alert.
            window_end: ISO timestamp, from the alert.
            direction: optional filter, "in" or "out".
            channel: optional filter such as cash_deposit, wire or mobile_wallet.
            limit: how many rows to return, at most 20.

        Returns:
            Transaction rows with txn_id, timestamp, amount, channel, counterparty,
            counterparty country and memo.
        """
        args: dict[str, Any] = {"account_id": account_id, "window_start": window_start,
                                "window_end": window_end, "limit": limit}
        if direction:
            args["direction"] = direction
        if channel:
            args["channel"] = channel
        return _call("list_transactions", args)

    def screen_counterparties(account_id: str, window_start: str, window_end: str) -> dict:
        """Screen the account's counterparties against the sanctions, PEP and adverse-media lists.

        Args:
            account_id: the masked account id.
            window_start: ISO timestamp, from the alert.
            window_end: ISO timestamp, from the alert.

        Returns:
            Each hit with the list entry, list type, match score and the amount involved.
        """
        return _call("screen_counterparties", {"account_id": account_id,
                                               "window_start": window_start,
                                               "window_end": window_end})

    def get_prior_cases(customer_id: str) -> dict:
        """Read earlier alerts and their dispositions for this customer.

        Args:
            customer_id: the customer id from get_customer.

        Returns:
            Prior cases with date, disposition and summary.
        """
        return _call("get_prior_cases", {"customer_id": customer_id})

    def get_policy(typology_id: str) -> dict:
        """Read the policy definition of a typology and the evidence it requires.

        Args:
            typology_id: one of structuring, mule_pass_through, high_risk_jurisdiction,
                dormant_burst, round_tripping, benign_explained.

        Returns:
            The typology description, the evidence required to escalate on it and the
            escalation note.
        """
        return _call("get_policy", {"typology_id": typology_id})

    return [get_alert, get_customer, compute_features, list_transactions,
            screen_counterparties, get_prior_cases, get_policy]
