"""The record of one triaged case."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class CaseResult:
    alert_id: str
    account_id: str
    decision: str
    typology: str
    confidence: float
    rationale: str
    narrative: str
    evidence_ids: list[str]
    tool_calls: int
    overrides: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    schema_ok: bool = True
    evidence_ok: bool = True
    numbers_ok: bool = True
    unsupported_numbers: list[str] = field(default_factory=list)
    model: str = ""
    latency_ms: int = 0
    events: int = 0

    def to_dict(self) -> dict:
        return asdict(self)
