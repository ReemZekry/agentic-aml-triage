"""Transaction-monitoring rules: the alert queue the agent works.

This is the part of the system that decides *what gets looked at*. It is
deliberately dumb and deterministic, the way a real monitoring system is: fixed
thresholds, no model. Most alerts it produces are false positives, which is the
problem the agent exists to solve.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .features import Features, compute_features
from .policy import Policy


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    name: str
    typology: str
    severity: str

    def fires(self, f: Features, policy: Policy) -> bool:
        raise NotImplementedError


class StructuringRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return f.near_threshold_count >= policy.structuring_min_deposits


class PassThroughRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return (
            f.outflow_count >= 3
            and f.pass_through_ratio >= policy.passthrough_ratio
            and f.residual_ratio <= policy.passthrough_max_residual
        )


class HighRiskGeoRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return f.high_risk_share >= policy.high_risk_share and f.high_risk_counterparty_count >= 2


class DormantBurstRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return (
            f.dormant_days >= policy.dormant_days
            and f.txn_count >= policy.dormant_min_txns
            and f.velocity_multiple >= policy.dormant_multiple
        )


class RoundAmountRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return (
            f.round_amount_count >= policy.round_amount_min_count
            and f.round_amount_share >= 0.50
        )


class VelocityRule(RuleSpec):
    def fires(self, f: Features, policy: Policy) -> bool:
        return f.velocity_multiple >= policy.velocity_multiple


RULES: tuple[RuleSpec, ...] = (
    StructuringRule("R-STRUCT-01", "Repeated cash deposits just under the reporting threshold", "structuring", "high"),
    PassThroughRule("R-PASSTHRU-01", "Funds in and out within 48h leaving little behind", "mule_pass_through", "high"),
    HighRiskGeoRule("R-GEO-01", "Material exposure to high-risk jurisdictions", "high_risk_jurisdiction", "high"),
    DormantBurstRule("R-DORMANT-01", "Dormant account reactivated with a burst of activity", "dormant_burst", "medium"),
    RoundAmountRule("R-ROUND-01", "Repeated large round-amount outbound transfers", "round_tripping", "medium"),
    VelocityRule("R-VELOCITY-01", "Inflow volume far above the expected profile", "structuring", "medium"),
)

RULES_BY_ID = {r.rule_id: r for r in RULES}


def generate_alerts(
    conn,
    policy: Policy,
    window_start: str,
    window_end: str,
    high_risk_jurisdictions: tuple[str, ...] | None = None,
) -> int:
    """Scan every active account over the window and write one alert per fired rule.

    Idempotent: alerts that already exist for the same account, rule and window are
    left alone, so re-running does not duplicate the queue.
    """
    kwargs = {}
    if high_risk_jurisdictions is not None:
        kwargs["high_risk_jurisdictions"] = high_risk_jurisdictions

    accounts = [r["account_id"] for r in conn.execute(
        "SELECT account_id FROM accounts WHERE status IN ('active', 'dormant')"
    )]
    existing = {
        (r["account_id"], r["rule_id"], r["window_start"])
        for r in conn.execute("SELECT account_id, rule_id, window_start FROM alerts")
    }
    generated = 0
    for account_id in accounts:
        f = compute_features(conn, account_id, window_start, window_end, policy, **kwargs)
        for rule in RULES:
            if not rule.fires(f, policy):
                continue
            if (account_id, rule.rule_id, window_start) in existing:
                continue
            generated += 1
            conn.execute(
                """INSERT INTO alerts (alert_id, account_id, rule_id, rule_name, typology,
                                       severity, window_start, window_end, generated_at, status)
                   VALUES (?,?,?,?,?,?,?,?,?, 'open')""",
                (
                    f"ALT{generated:04d}-{rule.rule_id}",
                    account_id,
                    rule.rule_id,
                    rule.name,
                    rule.typology,
                    rule.severity,
                    window_start,
                    window_end,
                    window_end,
                ),
            )
    conn.commit()
    return generated
