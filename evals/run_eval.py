"""Evaluation harness: the agent against the labelled alert queue, and two baselines.

    python -m evals.run_eval                 # deterministic offline model
    python -m evals.run_eval --model openai  # measure a hosted model instead

Everything is rebuilt from a fixed seed, so the numbers are reproducible: same
code, same data, same result.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile

from aml_triage.agents.pipeline import run_case
from aml_triage.audit import AuditLog, verify
from aml_triage.generator import build_database
from aml_triage.policy import Policy
from aml_triage.store import connect

ESCALATIONS = ("escalate_sar", "escalate_edd")


def _prf(tp: int, fp: int, tn: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    total = tp + fp + tn + fn
    return {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "false_positive_rate": round(fpr, 3),
        "escalation_rate": round((tp + fp) / total, 3) if total else 0.0,
        "alerts_closed": tn + fn,
    }


def run(model_name: str = "deterministic", seed: int = 7) -> dict:
    policy = Policy()
    tmp = tempfile.mkdtemp()
    db_path = os.path.join(tmp, "bank.db")
    audit_path = os.path.join(tmp, "audit.jsonl")
    conn = connect(db_path)
    stats = build_database(conn, policy, seed=seed)

    rows = conn.execute(
        """SELECT a.alert_id, a.severity, l.is_suspicious
             FROM alerts a JOIN labels l ON l.alert_id = a.alert_id
            ORDER BY a.alert_id"""
    ).fetchall()

    # Baseline 1: escalate everything, which is what an unstaffed queue does.
    b1 = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    # Baseline 2: escalate on rule severity alone, the usual first filter.
    b2 = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    for r in rows:
        truth = bool(r["is_suspicious"])
        b1["tp" if truth else "fp"] += 1
        high = r["severity"] == "high"
        if high and truth:
            b2["tp"] += 1
        elif high:
            b2["fp"] += 1
        elif truth:
            b2["fn"] += 1
        else:
            b2["tn"] += 1

    audit = AuditLog(audit_path)
    results = [run_case(conn, policy, audit, r["alert_id"], model=model_name) for r in rows]
    truth = {r["alert_id"]: bool(r["is_suspicious"]) for r in rows}
    typology = {r["alert_id"]: r["typology"] for r in conn.execute(
        "SELECT alert_id, typology FROM labels")}

    conf = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    per_typology: dict[str, dict[str, int]] = {}
    for res in results:
        t = truth[res.alert_id]
        e = res.decision in ESCALATIONS
        key = "tp" if (t and e) else "fp" if (not t and e) else "fn" if (t and not e) else "tn"
        conf[key] += 1
        bucket = per_typology.setdefault(typology[res.alert_id], {"total": 0, "escalated": 0})
        bucket["total"] += 1
        bucket["escalated"] += int(e)

    n = len(results)
    metrics = {
        "dataset": stats,
        "model": model_name,
        "alerts": n,
        "suspicious_alerts": sum(truth.values()),
        "baselines": {
            "escalate_everything": _prf(**b1),
            "severity_high_only": _prf(**b2),
        },
        "agent": {
            **_prf(**conf),
            "evidence_citation_valid_rate": round(sum(r.evidence_ok for r in results) / n, 3),
            "narrative_number_grounded_rate": round(sum(r.numbers_ok for r in results) / n, 3),
            "schema_valid_rate": round(sum(r.schema_ok for r in results) / n, 3),
            "mean_tool_calls": round(sum(r.tool_calls for r in results) / n, 2),
            "mean_tool_calls_per_case": round(sum(r.tool_calls for r in results) / n, 2),
            "mean_latency_ms": round(sum(r.latency_ms for r in results) / n, 1),
            "mean_adk_events": round(sum(r.events for r in results) / n, 1),
            "hard_rule_overrides": sum(
                1 for r in results if any(o.startswith("hard_rule") for o in r.overrides)),
            "fail_closed_cases": sum(1 for r in results if not r.schema_ok),
        },
        "recall_by_typology": {
            k: round(v["escalated"] / v["total"], 3) for k, v in sorted(per_typology.items())
        },
        "audit": {
            "records": None,
            "chain_verified": None,
        },
    }
    ok, seq, message = verify(audit_path)
    metrics["audit"] = {"chain_verified": ok, "message": message, "first_bad_record": seq,
                        "records": audit._seq}
    metrics["mismatches"] = [
        {"alert_id": r.alert_id, "decision": r.decision, "truth": truth[r.alert_id],
         "typology": typology[r.alert_id]}
        for r in results if (r.decision in ESCALATIONS) != truth[r.alert_id]
    ]
    return metrics


def _table(m: dict) -> str:
    a, b1, b2 = m["agent"], m["baselines"]["escalate_everything"], m["baselines"]["severity_high_only"]
    rows = [
        ("alerts escalated", f"{b1['escalation_rate']:.0%}", f"{b2['escalation_rate']:.0%}", f"{a['escalation_rate']:.0%}"),
        ("precision", f"{b1['precision']:.2f}", f"{b2['precision']:.2f}", f"{a['precision']:.2f}"),
        ("recall", f"{b1['recall']:.2f}", f"{b2['recall']:.2f}", f"{a['recall']:.2f}"),
        ("false positive rate", f"{b1['false_positive_rate']:.2f}", f"{b2['false_positive_rate']:.2f}",
         f"{a['false_positive_rate']:.2f}"),
        ("alerts closed", str(b1["alerts_closed"]), str(b2["alerts_closed"]), str(a["alerts_closed"])),
    ]
    out = ["| metric | escalate everything | severity high only | agent |", "|---|---|---|---|"]
    out += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} |" for r in rows]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="local",
                        help="local (offline deterministic analyst) or a Gemini model id")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", default="evals/results.json")
    args = parser.parse_args(argv)

    metrics = run(args.model, args.seed)
    print(_table(metrics))
    print()
    print(f"suspicious alerts {metrics['suspicious_alerts']} / {metrics['alerts']}")
    print(f"evidence citation valid {metrics['agent']['evidence_citation_valid_rate']:.0%}, "
          f"narrative numbers grounded {metrics['agent']['narrative_number_grounded_rate']:.0%}")
    print(f"mean tool calls {metrics['agent']['mean_tool_calls']}, "
          f"mean latency {metrics['agent']['mean_latency_ms']} ms, "
          f"mean ADK events {metrics['agent']['mean_adk_events']}")
    print(f"audit chain: {metrics['audit']['message']}")
    print("recall by typology: " + ", ".join(f"{k} {v:.0%}" for k, v in metrics["recall_by_typology"].items()))
    if metrics["mismatches"]:
        print(f"{len(metrics['mismatches'])} mismatches vs ground truth")
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(metrics, fh, indent=2)
        print(f"written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
