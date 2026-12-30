"""The ADK pipeline: an investigator with tools, then an adjudicator without them.

Splitting the two is the main structural control. The agent that gathers evidence can
call tools but cannot decide; the agent that decides has no tools, so it cannot invent a
transaction. Both are wrapped in callbacks that enforce the budget and check the answer.
"""
from __future__ import annotations

import asyncio
import json
import time

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from ..audit import AuditLog
from ..case import CaseResult
from ..guardrails import fail_closed
from ..policy import Policy
from ..tools import ToolLayer
from .callbacks import BRIEF_CLOSE, BRIEF_OPEN, CaseGuard
from .local_models import AdjudicatorLlm, InvestigatorLlm
from .tools import build_tools

INVESTIGATOR_INSTRUCTION = """You are the evidence-gathering half of a financial-crime triage
pipeline at a bank. You work one transaction-monitoring alert at a time.

Collect the evidence in this order, one tool call at a time:
1. get_alert
2. get_customer
3. compute_features
4. list_transactions (the largest rows in the window)
5. screen_counterparties
6. get_prior_cases
7. get_policy for the typology the features point to, if one does

You cannot decide the case. Do not recommend an action and do not write a narrative. When the
evidence is gathered, reply with a single JSON object and nothing else:

{"alert": {...}, "customer": {...}, "features": {...}, "transactions": {...},
 "screening": {...}, "priors": {...}}

Copy the tool responses into it unchanged. Do not add figures of your own, do not summarise the
numbers, and do not drop the transaction ids.
"""

ADJUDICATOR_INSTRUCTION = """You are the adjudicator in a financial-crime triage pipeline at a
bank. You receive a case file assembled by the investigator and you recommend one action.

You have no tools. Everything you may rely on is in the case file below. If the file does not
support a conclusion, say so by escalating.

{BRIEF_OPEN}
{case_file}
{BRIEF_CLOSE}

Reply with a single JSON object and nothing else:

{"decision": "escalate_sar" | "escalate_edd" | "close_false_positive",
 "typology": "structuring" | "mule_pass_through" | "high_risk_jurisdiction" | "dormant_burst" |
             "round_tripping" | "benign_explained",
 "confidence": 0.0 to 1.0,
 "evidence_ids": ["TXN0000123", ...],
 "rationale": "one paragraph, why this action",
 "narrative": "3 to 6 sentences for the case file, past tense"}

Rules:
- Every number you write must appear in the case file. Do not compute new figures.
- evidence_ids must be txn_id values from the case file's transactions, or the alert id.
- A sanctions match means escalate_sar. A PEP match is at least escalate_edd.
- Compare the activity with the declared profile before escalating. A cash-heavy business
  depositing near the reporting threshold is not structuring on its own.
- If the evidence is ambiguous, escalate_edd. Never close a case you cannot explain.
""".replace("{BRIEF_OPEN}", BRIEF_OPEN).replace("{BRIEF_CLOSE}", BRIEF_CLOSE)


def build_pipeline(layer: ToolLayer, audit: AuditLog, alert_id: str, policy: Policy,
                   model: str = "local") -> tuple[SequentialAgent, CaseGuard]:
    """Build the two-agent pipeline for one case, plus the guard that inspects its answer."""
    guard = CaseGuard(layer, audit, alert_id, policy, model)

    if model in ("local", "offline", "deterministic"):
        investigator_model = InvestigatorLlm(alert_id=alert_id)
        adjudicator_model = AdjudicatorLlm()
    else:
        # Any model ADK can resolve: "gemini-2.5-flash", "gemini-2.5-pro", a LiteLlm string.
        investigator_model = model
        adjudicator_model = model

    investigator = LlmAgent(
        name="investigator",
        model=investigator_model,
        description="Gathers the evidence for one alert and writes the case file.",
        instruction=INVESTIGATOR_INSTRUCTION,
        tools=build_tools(layer),
        output_key="case_file",
        before_tool_callback=guard.before_tool,
        after_tool_callback=guard.after_tool,
        after_model_callback=guard.after_investigator,
    )
    adjudicator = LlmAgent(
        name="adjudicator",
        model=adjudicator_model,
        description="Reads the case file and recommends an action. Has no tools.",
        instruction=ADJUDICATOR_INSTRUCTION,
        output_key="decision",
        after_model_callback=guard.after_adjudicator,
    )
    pipeline = SequentialAgent(
        name="aml_triage",
        description="Investigate one AML alert, then adjudicate it.",
        sub_agents=[investigator, adjudicator],
    )
    return pipeline, guard


async def run_case_async(conn, policy: Policy, audit: AuditLog, alert_id: str,
                         model: str = "local") -> CaseResult:
    started = time.time()
    layer = ToolLayer(conn, policy, audit)
    layer.case_id = alert_id
    pipeline, guard = build_pipeline(layer, audit, alert_id, policy, model)
    audit.append("case_start", {"case_id": alert_id, "model": model,
                                "tool_budget": layer.max_calls,
                                "pipeline": [a.name for a in pipeline.sub_agents]})

    runner = InMemoryRunner(agent=pipeline, app_name="aml_triage")
    session = await runner.session_service.create_session(app_name="aml_triage",
                                                          user_id="analyst")
    message = types.Content(role="user", parts=[types.Part(text=json.dumps({"alert_id": alert_id}))])

    events = 0
    try:
        async for _event in runner.run_async(user_id="analyst", session_id=session.id,
                                             new_message=message):
            events += 1
    except Exception as exc:                       # a model or transport failure
        audit.append("model_error", {"case_id": alert_id, "error": str(exc)})
        guard.findings.append(f"pipeline_error: {exc}")
        guard.overrides.append("fail_closed_pipeline_error")

    final = guard.final or fail_closed(alert_id, "the pipeline produced no decision")
    if guard.final is None and "fail_closed_pipeline_error" not in guard.overrides:
        guard.overrides.append("fail_closed_no_decision")

    return CaseResult(
        alert_id=alert_id,
        account_id=(guard.brief or {}).get("alert", {}).get("account_id", ""),
        decision=final["decision"],
        typology=final["typology"],
        confidence=float(final.get("confidence", 0.0)),
        rationale=final.get("rationale", ""),
        narrative=final.get("narrative", ""),
        evidence_ids=final.get("evidence_ids", []),
        tool_calls=layer.calls,
        overrides=guard.overrides,
        findings=guard.findings,
        schema_ok=guard.schema_ok,
        evidence_ok=guard.evidence_ok,
        numbers_ok=guard.numbers_ok,
        unsupported_numbers=guard.unsupported,
        model=model,
        latency_ms=int((time.time() - started) * 1000),
        events=events,
    )


def run_case(conn, policy: Policy, audit: AuditLog, alert_id: str, model: str = "local") -> CaseResult:
    """Synchronous wrapper for the CLI and the evaluation harness."""
    return asyncio.run(run_case_async(conn, policy, audit, alert_id, model))
