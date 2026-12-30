"""ADK callbacks: the guardrails, attached where ADK runs them.

Two jobs. Before a tool runs, the budget is checked. After the adjudicator answers, the
answer is parsed, checked against the evidence and the numbers the tools returned, put
through the hard rules, and replaced with a fail-closed escalation if it cannot be used.
The model never gets the last word on its own answer.
"""
from __future__ import annotations

import json
from typing import Any

from google.adk.models.llm_response import LlmResponse
from google.genai import types

from ..audit import AuditLog
from ..guardrails import (allowed_numbers, apply_hard_rules, check_numbers, extract_json,
                          fail_closed, validate_evidence, validate_schema)
from ..policy import Policy
from ..tools import ToolLayer

BRIEF_OPEN = "CASE FILE (JSON):"
BRIEF_CLOSE = "END CASE FILE"


def response_text(llm_response: LlmResponse) -> str:
    if not llm_response.content or not llm_response.content.parts:
        return ""
    return "".join(p.text or "" for p in llm_response.content.parts if p.text)


class CaseGuard:
    """Holds the state of one case's guardrails, shared by the agent callbacks."""

    def __init__(self, layer: ToolLayer, audit: AuditLog, alert_id: str, policy: Policy,
                 model_name: str):
        self.layer = layer
        self.audit = audit
        self.alert_id = alert_id
        self.policy = policy
        self.model_name = model_name
        self.final: dict | None = None
        self.overrides: list[str] = []
        self.findings: list[str] = []
        self.schema_ok = True
        self.evidence_ok = True
        self.numbers_ok = True
        self.unsupported: list[str] = []
        self.model_turns = 0
        self.brief: dict | None = None
        self._payloads: list[Any] = [policy.to_dict()]
        self._citable: set[str] = set()
        self._hits: list[dict] = []

    # ---------------------------------------------------------------- tool callbacks
    def before_tool(self, tool, args: dict, tool_context):
        if self.layer.calls >= self.layer.max_calls:
            self.audit.append("budget_exceeded", {"case_id": self.alert_id,
                                                  "tool": getattr(tool, "name", "")})
            return {"error": "tool budget is spent; write the case file with what you have"}
        return None

    def after_tool(self, tool, args: dict, tool_context, result: dict):
        name = getattr(tool, "name", "")
        if not isinstance(result, dict) or "error" in result:
            return None
        self._payloads.append(result)
        if name == "list_transactions":
            self._citable.update(t["txn_id"] for t in result.get("transactions", []))
        elif name == "get_alert":
            self._citable.add(result.get("alert_id"))
        elif name == "screen_counterparties":
            self._hits.extend(result.get("hits", []))
        return None

    # ------------------------------------------------------------- model callbacks
    def after_investigator(self, callback_context, llm_response: LlmResponse):
        text = response_text(llm_response)
        if not text:
            return None
        try:
            self.brief = extract_json(text)
            self.audit.append("case_file", {"case_id": self.alert_id, "brief": self.brief})
        except ValueError:
            self.findings.append("investigator produced no usable case file")
        return None

    def after_adjudicator(self, callback_context, llm_response: LlmResponse):
        text = response_text(llm_response)
        if not text:
            return None
        self.model_turns += 1
        self.audit.append("model_turn", {"case_id": self.alert_id, "agent": "adjudicator",
                                         "text": text[:4000]})

        try:
            final = extract_json(text)
        except ValueError:
            final = fail_closed(self.alert_id, "adjudicator reply was not JSON")
            self.overrides.append("fail_closed_no_decision")
            self.findings.append("adjudicator reply was not JSON")

        problems = validate_schema(final)
        if problems:
            self.findings.extend(problems)
            self.overrides.append("fail_closed_invalid_schema")
            self.schema_ok = False
            final = fail_closed(self.alert_id, "; ".join(problems))

        bad_ids = validate_evidence(final, self._citable)
        if bad_ids:
            self.findings.append(f"evidence_not_found: {', '.join(bad_ids)}")
            self.overrides.append("evidence_unverified")
            self.evidence_ok = False

        unsupported = check_numbers(final.get("narrative", "") + " " + final.get("rationale", ""),
                                    allowed_numbers(*self._payloads))
        if unsupported:
            self.findings.append(f"unsupported_numbers: {', '.join(unsupported[:8])}")
            self.overrides.append("narrative_number_unverified")
            self.numbers_ok = False
            self.unsupported = unsupported

        self.overrides.extend(apply_hard_rules(final, self._hits))
        self.final = final
        self.audit.append("decision", {"case_id": self.alert_id, "decision": final,
                                       "overrides": self.overrides, "findings": self.findings})
        return LlmResponse(content=types.Content(
            role="model", parts=[types.Part(text=json.dumps(final))]))
