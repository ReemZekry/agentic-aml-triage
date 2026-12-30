"""Tamper-evident audit trail.

Every tool call, model turn, guardrail result and decision is appended as one
JSON line. Each record carries the hash of the record before it, so removing or
editing a line breaks the chain and `verify()` names the first bad record.

An AML decision that cannot be reconstructed later is not defensible, which is
why this is a first-class part of the system and not a log file bolted on.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any

GENESIS = "0" * 64


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


class AuditLog:
    def __init__(self, path: str):
        self.path = path
        self._seq = 0
        self._last_hash = GENESIS
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        rec = json.loads(line)
                        self._seq = rec["seq"]
                        self._last_hash = rec["hash"]

    def append(self, event: str, payload: dict[str, Any]) -> dict:
        self._seq += 1
        body = {
            "seq": self._seq,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": event,
            "payload": payload,
            "prev_hash": self._last_hash,
        }
        body["hash"] = hashlib.sha256((self._last_hash + _canonical(body["payload"]) + event).encode()).hexdigest()
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(body, sort_keys=True, default=str) + "\n")
        self._last_hash = body["hash"]
        return body


def verify(path: str) -> tuple[bool, int | None, str]:
    """Recompute the chain. Returns (ok, first_bad_seq, message)."""
    prev = GENESIS
    expected_seq = 1
    if not os.path.exists(path):
        return False, None, f"no audit log at {path}"
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("seq") != expected_seq:
                return False, rec.get("seq"), f"sequence gap: expected {expected_seq}"
            if rec.get("prev_hash") != prev:
                return False, rec.get("seq"), "prev_hash does not match the previous record"
            body = {"seq": rec["seq"], "ts": rec["ts"], "event": rec["event"],
                    "payload": rec["payload"], "prev_hash": rec["prev_hash"]}
            recomputed = hashlib.sha256(
                (rec["prev_hash"] + _canonical(body["payload"]) + rec["event"]).encode()
            ).hexdigest()
            if recomputed != rec.get("hash"):
                return False, rec.get("seq"), "record hash does not match its contents"
            prev = rec["hash"]
            expected_seq += 1
    return True, None, f"{expected_seq - 1} records verified"
