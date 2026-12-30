"""Command line entry point.

    python -m aml_triage build-db --db data/bank.db
    python -m aml_triage alerts --db data/bank.db
    python -m aml_triage investigate --db data/bank.db --alert-id ALT0043-R-STRUCT-01
    python -m aml_triage run --db data/bank.db --limit 20
    python -m aml_triage verify-audit --audit audit.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .agents.pipeline import run_case
from .audit import AuditLog, verify
from .generator import WINDOW_END, WINDOW_START, build_database
from .policy import Policy
from .store import connect

DEFAULT_DB = "data/bank.db"
DEFAULT_AUDIT = "audit.jsonl"
MODEL_CHOICES = ["local", "gemini", "gemini-2.5-flash", "gemini-2.5-pro"]


def cmd_build_db(args) -> int:
    os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    if os.path.exists(args.db):
        os.remove(args.db)
    conn = connect(args.db)
    stats = build_database(conn, Policy(), seed=args.seed)
    print(json.dumps(stats, indent=2))
    print(f"window: {WINDOW_START} -> {WINDOW_END}")
    return 0


def cmd_alerts(args) -> int:
    conn = connect(args.db)
    rows = conn.execute(
        """SELECT a.alert_id, a.account_id, a.rule_id, a.severity, c.name, c.occupation
             FROM alerts a
             JOIN accounts ac ON ac.account_id = a.account_id
             JOIN customers c ON c.customer_id = ac.customer_id
            ORDER BY a.alert_id"""
    ).fetchall()
    for r in rows:
        print(f"{r['alert_id']:<26} {r['severity']:<7} {r['rule_id']:<14} {r['name'][:26]:<26} {r['occupation']}")
    print(f"\n{len(rows)} alerts")
    return 0


def cmd_investigate(args) -> int:
    conn = connect(args.db)
    audit = AuditLog(args.audit)
    result = run_case(conn, Policy(), audit, args.alert_id, model=args.model)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0
    print(f"alert      {result.alert_id}")
    print(f"decision   {result.decision}  ({result.typology}, confidence {result.confidence})")
    print(f"evidence   {', '.join(result.evidence_ids)}")
    print(f"steps      {result.tool_calls} tool calls, {result.events} ADK events, {result.latency_ms} ms")
    if result.overrides:
        print(f"overrides  {', '.join(result.overrides)}")
    if result.findings:
        print(f"findings   {'; '.join(result.findings)}")
    print("\nrationale\n" + result.rationale)
    print("\nnarrative\n" + result.narrative)
    return 0


def cmd_run(args) -> int:
    conn = connect(args.db)
    audit = AuditLog(args.audit)
    ids = [r["alert_id"] for r in conn.execute(
        "SELECT alert_id FROM alerts ORDER BY alert_id LIMIT ?", (args.limit,))]
    results = [run_case(conn, Policy(), audit, i, model=args.model) for i in ids]
    escalate = sum(1 for r in results if r.decision != "close_false_positive")
    print(f"{len(results)} alerts triaged: {escalate} escalated, {len(results) - escalate} closed")
    print(f"mean tool calls {sum(r.tool_calls for r in results) / max(1, len(results)):.1f}, "
          f"mean latency {sum(r.latency_ms for r in results) / max(1, len(results)):.0f} ms")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump([r.to_dict() for r in results], fh, indent=2)
        print(f"written to {args.out}")
    return 0


def cmd_verify(args) -> int:
    ok, seq, message = verify(args.audit)
    print(f"{'OK' if ok else 'BROKEN'}: {message}" + (f" (first bad record {seq})" if seq else ""))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aml_triage", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build-db", help="generate the synthetic bank and its alert queue")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_build_db)

    p = sub.add_parser("alerts", help="list the alert queue")
    p.add_argument("--db", default=DEFAULT_DB)
    p.set_defaults(func=cmd_alerts)

    for name, func, help_text in (("investigate", cmd_investigate, "triage one alert"),
                                  ("run", cmd_run, "triage the first N alerts")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--db", default=DEFAULT_DB)
        p.add_argument("--audit", default=DEFAULT_AUDIT)
        p.add_argument("--model", default="local", help="local (offline), gemini, or a model id")
        if name == "investigate":
            p.add_argument("--alert-id", required=True)
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--limit", type=int, default=10)
            p.add_argument("--out", default=None)
        p.set_defaults(func=func)

    p = sub.add_parser("verify-audit", help="recompute the audit hash chain")
    p.add_argument("--audit", default=DEFAULT_AUDIT)
    p.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
