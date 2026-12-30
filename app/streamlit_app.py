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
def ensure_bank(path: str) -> int:
    """Build the synthetic bank once per session if it is not on disk yet."""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        build_database(connect(path), Policy())
    conn = connect(path)
    count = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    conn.close()
    return count


def queue(path: str) -> list[dict]:
    conn = connect(path)                      # a fresh connection per run: Streamlit reruns in a worker thread
    rows = conn.execute(
        """SELECT a.alert_id, a.rule_id, a.severity, c.name, c.occupation
             FROM alerts a
             JOIN accounts ac ON ac.account_id = a.account_id
             JOIN customers c ON c.customer_id = ac.customer_id
            ORDER BY a.alert_id"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


st.title("AML alert triage")
st.caption("ADK pipeline: an investigator with tools, then an adjudicator that cannot see a tool. "
           "Guardrail callbacks and a hash-chained audit trail around both.")

model = st.sidebar.selectbox("Model", ["local", "gemini-2.5-flash"], index=0)
total = ensure_bank(DB)
st.sidebar.metric("Alerts in queue", total)
if st.sidebar.button("Rebuild synthetic bank"):
    if os.path.exists(DB):
        os.remove(DB)
    ensure_bank.clear()
    st.rerun()

rows = queue(DB)
left, right = st.columns([1, 1.35], gap="large")

with left:
    st.subheader("Queue")
    st.dataframe([{"alert": r["alert_id"], "rule": r["rule_id"], "severity": r["severity"]}
                  for r in rows[:40]], height=430, hide_index=True)

with right:
    alert_id = st.selectbox("Alert", [r["alert_id"] for r in rows], label_visibility="collapsed")
    picked = next(r for r in rows if r["alert_id"] == alert_id)
    st.subheader(alert_id)
    st.caption(f"{picked['name']} · {picked['occupation']} · rule {picked['rule_id']} · {picked['severity']} severity")
    if st.button("Triage this alert", type="primary"):
        audit = AuditLog(AUDIT)
        with st.spinner("investigator gathering evidence, adjudicator deciding"):
            st.session_state["result"] = run_case(connect(DB), Policy(), audit, alert_id,
                                                  model=model).to_dict()

    result = st.session_state.get("result")
    if result and result["alert_id"] == alert_id:
        c1, c2, c3 = st.columns(3)
        for col, label, value in ((c1, "Decision", result["decision"]),
                                  (c2, "Typology", result["typology"]),
                                  (c3, "Confidence", result["confidence"])):
            with col:
                st.caption(label)
                st.markdown(f"**{value}**")
        st.markdown("**Rationale**")
        st.write(result["rationale"])
        st.markdown("**Case narrative**")
        st.write(result["narrative"])
        st.markdown("**Evidence**  " + ", ".join(result["evidence_ids"]))
        checks = {
            "schema": result["schema_ok"], "evidence": result["evidence_ok"],
            "numbers": result["numbers_ok"], "no overrides": not result["overrides"],
        }
        st.markdown("**Guardrails**  " + "  ·  ".join(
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
