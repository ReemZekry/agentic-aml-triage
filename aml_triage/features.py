"""Deterministic feature computation over one account's transactions.

Every number the agent is allowed to cite comes from here. The model does no
arithmetic on raw rows: it asks for features, then has to quote them, and the
narrative validator checks that it did.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Any

from .policy import DEFAULT_HIGH_RISK_JURISDICTIONS, Policy


def _dt(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


@dataclass
class Features:
    account_id: str
    window_start: str
    window_end: str
    window_days: int

    txn_count: int
    inflow_count: int
    outflow_count: int
    inflow_total: float
    outflow_total: float
    net_flow: float

    cash_deposit_count: int
    cash_deposit_total: float
    largest_cash_deposit: float
    near_threshold_count: int
    near_threshold_total: float
    near_threshold_share: float

    pass_through_outflow_total: float
    pass_through_ratio: float
    residual_ratio: float

    distinct_counterparties_in: int
    distinct_counterparties_out: int
    top_counterparty_share: float

    high_risk_value: float
    high_risk_share: float
    high_risk_counterparty_count: int

    round_amount_count: int
    round_amount_share: float
    documented_outflow_share: float

    expected_monthly_volume: float
    velocity_multiple: float

    dormant_days: int
    account_age_days: int

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k, v in list(d.items()):
            if isinstance(v, float):
                d[k] = round(v, 4) if k.endswith(("ratio", "share", "multiple")) else round(v, 2)
        return d

    def signal_summary(self) -> list[str]:
        """Which typology signals the numbers support. Used by rules and the agent."""
        out = []
        if self.near_threshold_count >= 3:
            out.append("structuring")
        if self.pass_through_ratio >= 0.70 and self.residual_ratio <= 0.10:
            out.append("mule_pass_through")
        if self.high_risk_share >= 0.30:
            out.append("high_risk_jurisdiction")
        if self.dormant_days >= 90 and self.txn_count >= 5 and self.velocity_multiple >= 2.0:
            out.append("dormant_burst")
        if self.round_amount_count >= 5 and self.round_amount_share >= 0.50:
            out.append("round_tripping")
        return out


def compute_features(
    conn,
    account_id: str,
    window_start: str,
    window_end: str,
    policy: Policy,
    high_risk_jurisdictions: tuple[str, ...] = DEFAULT_HIGH_RISK_JURISDICTIONS,
) -> Features:
    """Compute every feature for one account over one window. Pure function of the data."""
    cur = conn.execute(
        """SELECT txn_id, ts, direction, amount, channel, counterparty_name,
                  counterparty_country, memo
             FROM transactions
            WHERE account_id = ? AND ts >= ? AND ts <= ?
         ORDER BY ts""",
        (account_id, window_start, window_end),
    )
    txns = [dict(r) for r in cur.fetchall()]

    start, end = _dt(window_start), _dt(window_end)
    window_days = max(1, (end - start).days)

    inflow = [t for t in txns if t["direction"] == "in"]
    outflow = [t for t in txns if t["direction"] == "out"]
    inflow_total = sum(t["amount"] for t in inflow)
    outflow_total = sum(t["amount"] for t in outflow)

    cash = [t for t in txns if t["channel"] == "cash_deposit"]
    low = policy.near_threshold_low * policy.reporting_threshold
    near = [t for t in cash if low <= t["amount"] < policy.reporting_threshold]

    # Pass-through: an outflow counts as passed through when an inflow of at least
    # that size landed in the preceding window, i.e. money that came in and left again.
    horizon = timedelta(hours=policy.passthrough_window_hours)
    inflow_times = [_dt(t["ts"]) for t in inflow]
    passed = 0.0
    for t in outflow:
        ts = _dt(t["ts"])
        if any(ts - horizon <= it <= ts for it in inflow_times):
            passed += t["amount"]
    pass_through_ratio = min(1.0, passed / inflow_total) if inflow_total else 0.0
    residual_ratio = max(0.0, inflow_total - outflow_total) / inflow_total if inflow_total else 0.0

    cp_in = {t["counterparty_name"] for t in inflow if t["counterparty_name"]}
    cp_out = {t["counterparty_name"] for t in outflow if t["counterparty_name"]}
    by_cp: dict[str, float] = {}
    for t in txns:
        if t["counterparty_name"]:
            by_cp[t["counterparty_name"]] = by_cp.get(t["counterparty_name"], 0.0) + t["amount"]
    total_volume = inflow_total + outflow_total
    top_share = max(by_cp.values()) / total_volume if by_cp and total_volume else 0.0

    hr_txns = [t for t in txns if (t["counterparty_country"] or "") in high_risk_jurisdictions]
    hr_value = sum(t["amount"] for t in hr_txns)

    doc_re = re.compile(r"invoice|contract|rent|payroll|salary|supplier|utilities|settlement|bill of lading|bonus",
                        re.I)
    documented = [t for t in outflow if doc_re.search(t["memo"] or "")]
    documented_share = len(documented) / len(outflow) if outflow else 0.0

    round_out = [
        t for t in outflow
        if t["amount"] >= policy.round_amount_floor and t["amount"] % 1000 == 0
    ]

    prof = conn.execute(
        """SELECT c.expected_monthly_volume, a.opened_date
             FROM accounts a JOIN customers c ON c.customer_id = a.customer_id
            WHERE a.account_id = ?""",
        (account_id,),
    ).fetchone()
    expected = float(prof["expected_monthly_volume"]) if prof else 0.0
    opened = prof["opened_date"] if prof else window_start

    prev = conn.execute(
        "SELECT MAX(ts) FROM transactions WHERE account_id = ? AND ts < ?",
        (account_id, window_start),
    ).fetchone()[0]
    baseline = _dt(prev) if prev else _dt(opened)
    dormant_days = max(0, (start - baseline).days)
    account_age_days = max(0, (start - _dt(opened)).days)

    monthly_inflow = inflow_total * 30.0 / window_days

    return Features(
        account_id=account_id,
        window_start=window_start,
        window_end=window_end,
        window_days=window_days,
        txn_count=len(txns),
        inflow_count=len(inflow),
        outflow_count=len(outflow),
        inflow_total=round(inflow_total, 2),
        outflow_total=round(outflow_total, 2),
        net_flow=round(inflow_total - outflow_total, 2),
        cash_deposit_count=len(cash),
        cash_deposit_total=round(sum(t["amount"] for t in cash), 2),
        largest_cash_deposit=round(max((t["amount"] for t in cash), default=0.0), 2),
        near_threshold_count=len(near),
        near_threshold_total=round(sum(t["amount"] for t in near), 2),
        near_threshold_share=round(len(near) / len(cash), 4) if cash else 0.0,
        pass_through_outflow_total=round(passed, 2),
        pass_through_ratio=round(pass_through_ratio, 4),
        residual_ratio=round(residual_ratio, 4),
        distinct_counterparties_in=len(cp_in),
        distinct_counterparties_out=len(cp_out),
        top_counterparty_share=round(top_share, 4),
        high_risk_value=round(hr_value, 2),
        high_risk_share=round(hr_value / total_volume, 4) if total_volume else 0.0,
        high_risk_counterparty_count=len(hr_txns),
        round_amount_count=len(round_out),
        round_amount_share=round(len(round_out) / len(outflow), 4) if outflow else 0.0,
        documented_outflow_share=round(documented_share, 4),
        expected_monthly_volume=round(expected, 2),
        velocity_multiple=round(monthly_inflow / expected, 4) if expected else 0.0,
        dormant_days=dormant_days,
        account_age_days=account_age_days,
    )
