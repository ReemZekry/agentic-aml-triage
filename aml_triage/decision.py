"""The decision policy, as plain functions.

This is the reference analyst: given a case brief (profile, features, transactions,
screening results, prior cases) it recommends an action and writes the case narrative.
It is deterministic and offline, which is what makes the evaluation reproducible, and it
is deliberately separate from the agent framework so it can be unit-tested and swapped.

With a hosted model the same job is done by the model instead; the guardrails around the
answer do not change.
"""
from __future__ import annotations

import re

CASH_HEAVY = ("retail shop owner", "restaurant owner", "wholesale grocer", "fuel station owner")
TRADE = ("import/export",)
DOC_RE = re.compile(r"invoice|contract|rent|payroll|salary|supplier|utilities|settlement|"
                    r"bill of lading|bonus", re.I)
EXPLAINED_CREDIT_RE = re.compile(r"bonus|salary|payroll", re.I)

_RANK = {"close_false_positive": 0, "escalate_edd": 1, "escalate_sar": 2}


def decide_case(brief: dict) -> dict:
    """Recommend an action for one case and write its rationale and narrative."""
    alert = brief["alert"]
    customer = brief.get("customer") or {}
    f = brief["features"]
    rows = (brief.get("transactions") or {}).get("transactions", []) or []
    hits = (brief.get("screening") or {}).get("hits", []) or []
    priors = (brief.get("priors") or {}).get("cases", []) or []

    occupation = (customer.get("occupation") or "").lower()
    sanctions = [h for h in hits if h["list_type"] == "sanctions"]
    peps = [h for h in hits if h["list_type"] == "pep"]
    adverse = [h for h in hits if h["list_type"] == "adverse_media"]
    evidence = [t["txn_id"] for t in rows][:6]
    explained_credit = next((t.get("memo") for t in rows
                             if EXPLAINED_CREDIT_RE.search(t.get("memo") or "")), "")

    velocity = f["velocity_multiple"]
    documented = f["documented_outflow_share"]
    prior_sar = any(c["disposition"] == "sar_filed" for c in priors)

    if sanctions:
        hit = sanctions[0]
        return _final("escalate_sar", "high_risk_jurisdiction", 0.95,
                      f"Sanctions list hit on counterparty {hit['counterparty_name']} "
                      f"({hit['list_entry']}). A sanctions match is escalated whatever the rest of "
                      f"the case shows.", f, evidence, alert)

    decision, typology, confidence = "close_false_positive", "benign_explained", 0.78
    reasons: list[str] = []

    def escalate(kind: str, typ: str, conf: float, why: str) -> None:
        nonlocal decision, typology, confidence
        if _RANK[kind] > _RANK[decision]:
            decision, typology, confidence = kind, typ, conf
        elif _RANK[kind] == _RANK[decision]:
            confidence = max(confidence, conf)
        reasons.append(why)

    if f["near_threshold_count"] >= 3:
        if velocity >= 2.0 or occupation not in CASH_HEAVY:
            escalate("escalate_sar", "structuring", 0.86,
                     f"{f['near_threshold_count']} cash deposits just under the reporting threshold "
                     f"total {f['near_threshold_total']} against an expected monthly volume of "
                     f"{f['expected_monthly_volume']} ({velocity:.1f}x).")
        else:
            reasons.append(
                f"Deposits near the reporting threshold are consistent with takings for a {occupation} "
                f"({velocity:.1f}x expected volume, {f['near_threshold_count']} deposits).")

    if f["pass_through_ratio"] >= 0.70 and f["residual_ratio"] <= 0.10:
        corroborating = []
        if velocity >= 2.0:
            corroborating.append(f"volume {velocity:.1f}x the expected profile")
        if f["high_risk_share"] >= 0.30:
            corroborating.append(f"{f['high_risk_share']:.1%} of value to high-risk jurisdictions")
        if documented < 0.50:
            corroborating.append(f"only {documented:.1%} of outflows carry a document reference")
        if f["account_age_days"] < 90:
            corroborating.append(f"account opened {f['account_age_days']} days before the window")
        if corroborating:
            escalate("escalate_edd", "mule_pass_through", 0.84,
                     f"{f['pass_through_ratio']:.1%} of inflows leave within 48 hours across "
                     f"{f['distinct_counterparties_in']} senders, leaving {f['residual_ratio']:.1%} "
                     f"behind; corroborated by " + ", ".join(corroborating) + ".")
        else:
            reasons.append(
                f"Funds move in and out within 48 hours ({f['pass_through_ratio']:.1%} of inflows) but "
                f"this is an operating account: {velocity:.1f}x expected volume, "
                f"{documented:.1%} of outflows carry a document reference and it has been open "
                f"{f['account_age_days']} days.")

    if f["high_risk_share"] >= 0.30:
        if occupation in TRADE and documented >= 0.50 and velocity <= 2.0:
            reasons.append(
                f"{f['high_risk_share']:.1%} of value touches a high-risk jurisdiction, consistent "
                f"with trade flows and documented by invoices on {documented:.1%} of outflows.")
        else:
            escalate("escalate_edd", "high_risk_jurisdiction", 0.80,
                     f"{f['high_risk_share']:.1%} of value ({f['high_risk_value']}) moves to or from "
                     f"high-risk jurisdictions with no trade explanation on a {occupation} profile.")

    if f["dormant_days"] >= 90 and velocity >= 2.0 and f["txn_count"] >= 5:
        escalate("escalate_edd", "dormant_burst", 0.82,
                 f"Inactive for {f['dormant_days']} days, then {f['txn_count']} transactions worth "
                 f"{f['inflow_total']} ({velocity:.1f}x expected volume).")

    if f["round_amount_count"] >= 5 and documented < 0.50:
        escalate("escalate_edd", "round_tripping", 0.78,
                 f"{f['round_amount_count']} outbound transfers are large round amounts, and only "
                 f"{documented:.1%} of outflows carry an invoice or contract reference.")

    if decision == "close_false_positive" and velocity >= 3.0:
        if explained_credit:
            reasons.append(f"Volume is {velocity:.1f}x the expected profile, explained by a credit "
                           f"memoed '{explained_credit}'.")
        else:
            escalate("escalate_edd", "structuring", 0.6,
                     f"Inflow volume is {velocity:.1f}x the expected profile with nothing on file to "
                     f"explain it.")

    if prior_sar and decision == "close_false_positive":
        escalate("escalate_edd", "structuring", 0.7,
                 "A SAR was filed on this relationship before; closing on the same behaviour needs a "
                 "reviewer.")

    if peps and decision == "close_false_positive":
        escalate("escalate_edd", "high_risk_jurisdiction", 0.72,
                 f"Counterparty {peps[0]['counterparty_name']} matches a PEP entry.")

    if adverse:
        reasons.append(f"Adverse media matched {len(adverse)} counterparties and was reviewed.")

    if not reasons:
        reasons.append(
            f"Activity matches the declared profile: {f['inflow_total']} in against an expected "
            f"monthly volume of {f['expected_monthly_volume']} ({velocity:.1f}x).")

    if decision == "close_false_positive":
        typology = "benign_explained"
        confidence = max(confidence, 0.75)

    return _final(decision, typology, confidence, " ".join(reasons), f, evidence, alert)


def _final(decision, typology, confidence, rationale, f, txn_ids, alert) -> dict:
    return {
        "decision": decision,
        "typology": typology,
        "confidence": round(confidence, 2),
        "evidence_ids": txn_ids or [alert["alert_id"]],
        "rationale": rationale,
        "narrative": narrative_for(decision, f, txn_ids, alert),
    }


def narrative_for(decision: str, f: dict, txn_ids: list[str], alert: dict) -> str:
    """A case-file paragraph. Every figure here comes from the features payload."""
    parts = [
        f"Between {f['window_start']} and {f['window_end']} the account processed {f['txn_count']} "
        f"transactions: {f['inflow_count']} credits totalling {f['inflow_total']} and "
        f"{f['outflow_count']} debits totalling {f['outflow_total']}."
    ]
    if f["near_threshold_count"] >= 3:
        parts.append(
            f"Of {f['cash_deposit_count']} cash deposits, {f['near_threshold_count']} fell just under "
            f"the reporting threshold and together came to {f['near_threshold_total']}.")
    if f["pass_through_ratio"] >= 0.70:
        n = f["distinct_counterparties_in"]
        parts.append(
            f"{f['pass_through_ratio']:.1%} of the value received left the account within 48 hours, "
            f"across {n} sender{'s' if n != 1 else ''}, leaving {f['residual_ratio']:.1%} behind.")
    if f["high_risk_share"] >= 0.30:
        parts.append(
            f"Payments touching high-risk jurisdictions account for {f['high_risk_share']:.1%} of "
            f"value ({f['high_risk_value']}) across {f['high_risk_counterparty_count']} transactions.")
    if f["dormant_days"] >= 90:
        parts.append(f"The account had been inactive for {f['dormant_days']} days before this activity.")
    if f["round_amount_count"] >= 5:
        parts.append(
            f"{f['round_amount_count']} outbound transfers were large round amounts, "
            f"{f['round_amount_share']:.1%} of all debits.")
    parts.append(
        f"Volume is {f['velocity_multiple']:.1f}x the expected monthly figure of "
        f"{f['expected_monthly_volume']} and {f['documented_outflow_share']:.1%} of outflows carry an "
        f"invoice or contract reference.")
    if decision == "close_false_positive":
        parts.append(
            f"The activity is consistent with the declared occupation and the counterparties screened "
            f"clear. Alert {alert['alert_id']} is closed as a false positive; no further action is "
            f"required.")
    else:
        first = txn_ids[0] if txn_ids else alert["alert_id"]
        parts.append(
            f"Supporting transaction {first} and the statement extract for the window are held on file. "
            f"The case is recommended for escalation under alert {alert['alert_id']}.")
    return " ".join(parts)
