"""Investigation policy: thresholds, the typology library, and the agent's limits.

Every threshold in here is a knob a compliance team owns. The agent reads them
through tools and has to quote them; it never invents a number and never decides
a threshold itself.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Policy:
    """Thresholds for alert generation and for the decision policy."""

    # The reporting threshold the structuring rules are anchored to (currency units).
    reporting_threshold: float = 10_000.0
    # A cash deposit counts as "near threshold" inside [low, 1.0) x reporting_threshold.
    near_threshold_low: float = 0.80

    structuring_min_deposits: int = 3
    structuring_window_days: int = 30

    velocity_multiple: float = 3.0

    high_risk_share: float = 0.30

    passthrough_ratio: float = 0.70
    passthrough_max_residual: float = 0.10
    passthrough_window_hours: int = 48

    dormant_days: int = 90
    dormant_min_txns: int = 5
    dormant_multiple: float = 2.0

    round_amount_floor: float = 5_000.0
    round_amount_min_count: int = 5

    # Guardrails around the agent itself.
    max_tool_calls: int = 8
    max_steps: int = 12
    escalate_min_signals: int = 2
    max_narrative_words: int = 220

    def to_dict(self) -> dict:
        return asdict(self)


# Illustrative ISO-3166 alpha-2 codes for the synthetic demo bank. In production
# this list is data loaded from your jurisdiction's official sources (FATF call for
# action, OFAC sanctions programmes, the EU high-risk third-country list) and is
# reviewed on a schedule. It is a policy input, not a judgement the model makes.
DEFAULT_HIGH_RISK_JURISDICTIONS: tuple[str, ...] = (
    "IR", "KP", "SY", "MM", "AF", "YE", "SS", "PA", "VG", "LB",
)


@dataclass(frozen=True)
class Typology:
    """One money-laundering typology: what it looks like and what proves it."""

    typology_id: str
    name: str
    rule_id: str
    description: str
    evidence_required: tuple[str, ...]
    escalation_note: str


TYPOLOGIES: dict[str, Typology] = {
    t.typology_id: t
    for t in (
        Typology(
            typology_id="structuring",
            name="Structuring / smurfing",
            rule_id="R-STRUCT-01",
            description=(
                "Cash deposits sized just under the reporting threshold, repeated across "
                "branches or days, so that no single transaction triggers a report while the "
                "aggregate does."
            ),
            evidence_required=("near-threshold deposit list", "customer expected volume"),
            escalation_note="File a SAR when the deposits are unexplained by the customer profile.",
        ),
        Typology(
            typology_id="mule_pass_through",
            name="Mule account / rapid pass-through",
            rule_id="R-PASSTHRU-01",
            description=(
                "Funds arrive from several unrelated parties and leave again within one or two "
                "days, leaving almost no balance behind. The account behaves as a conduit rather "
                "than as a store of value."
            ),
            evidence_required=("inflow list", "outflow list", "residual balance ratio"),
            escalation_note="Escalate for enhanced due diligence; consider account restriction.",
        ),
        Typology(
            typology_id="high_risk_jurisdiction",
            name="High-risk jurisdiction exposure",
            rule_id="R-GEO-01",
            description=(
                "A material share of value moves to or from jurisdictions on the bank's high-risk "
                "list, especially where the customer's stated business does not explain the corridor."
            ),
            evidence_required=("counterparty countries with amounts", "customer business profile"),
            escalation_note="Escalate for enhanced due diligence on the corridor and the counterparties.",
        ),
        Typology(
            typology_id="dormant_burst",
            name="Dormant account reactivation",
            rule_id="R-DORMANT-01",
            description=(
                "An account that has been inactive for months suddenly processes a burst of "
                "transactions far above its historic and expected volume."
            ),
            evidence_required=("last activity date", "burst transaction list"),
            escalation_note="Escalate and confirm the customer still controls the account.",
        ),
        Typology(
            typology_id="round_tripping",
            name="Round-amount layering",
            rule_id="R-ROUND-01",
            description=(
                "Repeated outbound transfers in large round amounts, a pattern typical of layering "
                "where value is moved to break the audit trail rather than to pay a specific invoice."
            ),
            evidence_required=("outbound transfer list", "counterparty concentration"),
            escalation_note="Escalate and request invoices or contracts for the transfers.",
        ),
        Typology(
            typology_id="benign_explained",
            name="Alert explained by the customer profile",
            rule_id="-",
            description=(
                "The activity that triggered the alert is consistent with the customer's stated "
                "occupation, expected volume and historic behaviour, and the counterparties are "
                "explained."
            ),
            evidence_required=("customer profile", "transaction history", "counterparty screening"),
            escalation_note="Close with a documented rationale; no SAR.",
        ),
    )
}

DECISION_TYPES = ("escalate_sar", "escalate_edd", "close_false_positive")


def get_typology(typology_id: str) -> dict:
    """Policy text for one typology, as returned by the get_policy tool."""
    t = TYPOLOGIES.get(typology_id)
    if t is None:
        raise KeyError(f"unknown typology: {typology_id}")
    return {
        "typology_id": t.typology_id,
        "name": t.name,
        "rule_id": t.rule_id,
        "description": t.description,
        "evidence_required": list(t.evidence_required),
        "escalation_note": t.escalation_note,
    }
