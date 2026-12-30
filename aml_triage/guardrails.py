"""The checks that sit between a model's answer and a case file.

Pure functions, no framework: the ADK callbacks call them, and so do the tests. A
figure is grounded only if a tool returned it, evidence ids have to exist, the schema
is a closed set, and two rules (sanctions, PEP) override whatever the model decided.
"""
from __future__ import annotations

import re
from typing import Any

from .policy import DECISION_TYPES, TYPOLOGIES

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2})?")
ID_RE = re.compile(r"\b(?:TXN|ALT|CASE|WL|AC)[0-9A-Za-z\-]*")
NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    stripped = ID_RE.sub(" ", DATE_RE.sub(" ", text or ""))
    return [m.group(0) for m in NUM_RE.finditer(stripped)]


def _as_float(token: str) -> float | None:
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def allowed_numbers(*payloads: Any) -> set[float]:
    """Every number a tool actually returned, in the forms a writer might use."""
    out: set[float] = set()

    def walk(value):
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v)
        elif isinstance(value, bool):
            return
        elif isinstance(value, (int, float)):
            out.add(float(value))
            out.add(round(float(value), 2))
            out.add(round(float(value) * 100, 4))      # ratios quoted as percentages
        elif isinstance(value, str):
            for tok in numbers_in(value):
                n = _as_float(tok)
                if n is not None:
                    out.add(n)

    for p in payloads:
        walk(p)
    return out


def check_numbers(text: str, allowed: set[float]) -> list[str]:
    """A figure is grounded when it equals a tool value at the precision it was written."""
    bad = []
    for tok in numbers_in(text):
        n = _as_float(tok)
        if n is None:
            continue
        decimals = len(tok.split(".")[1]) if "." in tok else 0
        tolerance = 0.5 * 10.0 ** (-decimals) + 1e-9     # half a unit of the precision written
        if not any(abs(n - v) <= tolerance for v in allowed):
            bad.append(tok)
    return bad


def extract_json(text: str) -> dict:
    """Pull one JSON object out of a model reply, tolerating fences and prose."""
    import json
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    if fence:
        return json.loads(fence.group(1))
    start = (text or "").find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object in model reply")


def validate_schema(final: dict) -> list[str]:
    problems = []
    if final.get("decision") not in DECISION_TYPES:
        problems.append(f"bad decision '{final.get('decision')}'")
    if final.get("typology") not in TYPOLOGIES:
        problems.append(f"bad typology '{final.get('typology')}'")
    if not isinstance(final.get("evidence_ids"), list) or not final.get("evidence_ids"):
        problems.append("evidence_ids must be a non-empty list")
    if not str(final.get("rationale", "")).strip():
        problems.append("rationale is empty")
    if not str(final.get("narrative", "")).strip():
        problems.append("narrative is empty")
    return problems


def validate_evidence(final: dict, citable: set[str]) -> list[str]:
    """Drop evidence ids the tools never returned. Returns the ids that were dropped."""
    ids = final.get("evidence_ids") or []
    bad = [i for i in ids if i not in citable]
    if bad:
        kept = [i for i in ids if i in citable]
        final["evidence_ids"] = kept or sorted(citable)[:1]
    return bad


def apply_hard_rules(final: dict, screening_hits: list[dict]) -> list[str]:
    """Rules the model does not get a vote on. Returns the overrides applied."""
    overrides = []
    if any(h["list_type"] == "sanctions" for h in screening_hits) and final["decision"] != "escalate_sar":
        final["decision"] = "escalate_sar"
        final["rationale"] = ("A sanctions list match was found on a counterparty; escalation is "
                              "mandatory. " + final.get("rationale", ""))
        overrides.append("hard_rule_sanctions_match")
    elif any(h["list_type"] == "pep" for h in screening_hits) and final["decision"] == "close_false_positive":
        final["decision"] = "escalate_edd"
        overrides.append("hard_rule_pep_match")
    return overrides


def fail_closed(alert_id: str, why: str) -> dict:
    return {
        "decision": "escalate_edd",
        "typology": "benign_explained",
        "confidence": 0.0,
        "evidence_ids": [alert_id],
        "rationale": f"Automated triage did not produce a usable decision ({why}); escalated to a human reviewer.",
        "narrative": "Automated triage did not complete for this alert. It is escalated for manual review.",
    }
