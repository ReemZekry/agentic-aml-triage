"""Reviewer console: the queue on the left, one case in full on the right.

    streamlit run app/streamlit_app.py

Runs offline with the local model, so a reviewer with no API key sees the same decision,
the same guardrail results and the same audit trail a Gemini run would produce.
"""
from __future__ import annotations

import json
import os

import streamlit as st

from aml_triage.agents.pipeline import run_case
from aml_triage.audit import AuditLog, verify
from aml_triage.generator import build_database
from aml_triage.policy import Policy
from aml_triage.store import connect

DB = os.environ.get("AML_DB", "data/bank.db")
AUDIT = os.environ.get("AML_AUDIT", "audit.jsonl")

st.set_page_config(page_title="AML alert triage", layout="wide")


@st.cache_resource
def get_conn(path: str):
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        build_database(connect(path), Policy())
    return connect(path)


def queue(conn):
    return conn.execute(
        """SELECT a.alert_id, a.rule_id, a.severity, c.name, c.occupation, a.typology
             FROM alerts a
             JOIN accounts ac ON ac.account_id = a.account_id
             JOIN customers c ON c.customer_id = ac.customer_id
            ORDER BY a.alert_id"""
    ).fetchall()


st.title("AML alert triage")
st.caption("ADK pipeline: investigator with tools, then an adjudicator that cannot see a tool. "
           "Guardrails and a hash-chained audit trail around both.")

conn = get_conn(DB)
rows = queue(conn)
model = st.sidebar.selectbox("Model", ["local", "gemini-2.5-flash"], index=0)
st.sidebar.metric("Alerts in queue", len(rows))
if st.sidebar.button("Rebuild synthetic bank"):
    os.remove(DB) if os.path.exists(DB) else None
    get_conn.clear()
    st.rerun()

col_queue, col_case = st.columns([1, 2])

with col_queue:
    st.subheader("Queue")
    labels = [f"{r['alert_id']}  {r['rule_id']}" for r in rows]
    chosen = st.radio("Pick an alert", labels, label_visibility="collapsed")
    st.dataframe(
        [{"alert": r["alert_id"], "rule": r["rule_id"], "severity": r["severity"],
          "customer": r["name"], "occupation": r["occupation"]} for r in rows[:12]],
        height=320, use_container_width=True)

with col_case:
    alert_id = chosen.split("  ")[0]
    st.subheader(alert_id)
    if st.button("Triage this alert", type="primary"):
        audit = AuditLog(AUDIT)
        with st.spinner("investigator gathering evidence, adjudicator deciding"):
            st.session_state["result"] = run_case(conn, Policy(), audit, alert_id, model=model).to_dict()

    result = st.session_state.get("result")
    if result and result["alert_id"] == alert_id:
        c1, c2, c3 = st.columns(3)
        c1.metric("Decision", result["decision"])
        c2.metric("Typology", result["typology"])
        c3.metric("Confidence", result["confidence"])
        st.write("**Rationale**")
        st.write(result["rationale"])
        st.write("**Case narrative**")
        st.write(result["narrative"])
        st.write("**Evidence**  " + ", ".join(result["evidence_ids"]))
        checks = {
            "schema": result["schema_ok"], "evidence": result["evidence_ok"],
            "numbers": result["numbers_ok"], "no overrides": not result["overrides"],
        }
        st.write("**Guardrails**  " + "  ".join(
            f"{'ok' if ok else 'flagged'}: {name}" for name, ok in checks.items()))
        if result["overrides"]:
            st.warning(", ".join(result["overrides"]))
        if result["findings"]:
            st.info("; ".join(result["findings"]))
        with st.expander("Audit trail for this case"):
            if os.path.exists(AUDIT):
                events = []
                with open(AUDIT, encoding="utf-8") as fh:
                    for line in fh:
                        rec = json.loads(line)
                        if rec["payload"].get("case_id") == alert_id:
                            events.append(rec)
                st.write(f"{len(events)} records")
                st.json([{"seq": e["seq"], "event": e["event"]} for e in events])
                ok, _, message = verify(AUDIT)
                st.caption(("chain verified: " if ok else "chain broken: ") + message)
