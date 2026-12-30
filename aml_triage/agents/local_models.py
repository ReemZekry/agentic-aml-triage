"""Local ADK models: the deterministic analyst, plugged in where Gemini would go.

ADK lets you swap the model behind an agent (``BaseLlm``). These two implement the
investigator and the adjudicator offline, which is what lets a reviewer clone the repo
and run the whole ADK pipeline, callbacks and all, with no API key and no network.
Point the same agents at Gemini with ``--model gemini`` and nothing else changes.
"""
from __future__ import annotations

import json
from typing import AsyncGenerator

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from ..decision import decide_case
from ..guardrails import extract_json, fail_closed
from .callbacks import BRIEF_CLOSE, BRIEF_OPEN


def _text_of(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = getattr(content, "parts", None) or []
    return "".join(getattr(p, "text", "") or "" for p in parts)


def _seen_responses(llm_request) -> dict[str, dict]:
    seen: dict[str, dict] = {}
    for content in llm_request.contents or []:
        for part in content.parts or []:
            fr = getattr(part, "function_response", None)
            if fr and fr.name:
                seen[fr.name] = fr.response if isinstance(fr.response, dict) else dict(fr.response or {})
    return seen


def _call(name: str, **args) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(name=name, args=args))]))


def _say(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


class InvestigatorLlm(BaseLlm):
    """Follows the fixed investigation order, then writes the case file."""

    model: str = "local-investigator"
    alert_id: str = ""

    async def generate_content_async(self, llm_request, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        seen = _seen_responses(llm_request)

        def got(name: str) -> dict | None:
            value = seen.get(name)
            return value if value and "error" not in value else None

        alert = got("get_alert")
        if alert is None:
            yield _call("get_alert", alert_id=self.alert_id)
            return
        account = alert["account_id"]
        window = {"window_start": alert["window_start"], "window_end": alert["window_end"]}

        customer = got("get_customer")
        if customer is None:
            yield _call("get_customer", account_id=account)
            return

        features = got("compute_features")
        if features is None:
            yield _call("compute_features", account_id=account, **window)
            return

        transactions = got("list_transactions")
        if transactions is None:
            yield _call("list_transactions", account_id=account, limit=8, **window)
            return

        screening = got("screen_counterparties")
        if screening is None:
            yield _call("screen_counterparties", account_id=account, **window)
            return

        priors = got("get_prior_cases")
        if priors is None:
            yield _call("get_prior_cases", customer_id=customer["customer_id"])
            return

        brief = {"alert": alert, "customer": customer, "features": features,
                 "transactions": transactions, "screening": screening, "priors": priors}
        yield _say(json.dumps(brief))


class AdjudicatorLlm(BaseLlm):
    """Reads the case file and applies the decision policy. It has no tools, so it cannot
    invent evidence, and its answer goes through the same guardrails as a hosted model's."""

    model: str = "local-adjudicator"

    async def generate_content_async(self, llm_request, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        haystack = _text_of(llm_request.config.system_instruction if llm_request.config else None)
        haystack += "\n" + "\n".join(_text_of(c) for c in llm_request.contents or [])

        brief = None
        if BRIEF_OPEN in haystack and BRIEF_CLOSE in haystack:
            raw = haystack.split(BRIEF_OPEN, 1)[1].split(BRIEF_CLOSE, 1)[0]
            try:
                brief = extract_json(raw)
            except ValueError:
                brief = None
        if brief is None:
            yield _say(json.dumps(fail_closed("unknown", "no case file reached the adjudicator")))
            return
        yield _say(json.dumps(decide_case(brief)))
