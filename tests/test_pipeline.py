"""The ADK pipeline end to end, offline: two agents, real tools, real callbacks."""
import os
import tempfile
import unittest

from aml_triage.agents.local_models import AdjudicatorLlm
from aml_triage.agents.pipeline import build_pipeline, run_case
from aml_triage.audit import AuditLog, verify
from aml_triage.generator import build_database
from aml_triage.policy import Policy
from aml_triage.store import connect
from aml_triage.tools import ToolLayer

ESCALATIONS = ("escalate_sar", "escalate_edd")


class TestPipelineOnGeneratedBank(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.conn = connect(os.path.join(cls.tmp, "bank.db"))
        build_database(cls.conn, Policy())

    def _alert_for(self, typology):
        return self.conn.execute(
            """SELECT a.alert_id FROM alerts a JOIN labels l ON l.alert_id = a.alert_id
                WHERE l.typology = ? ORDER BY a.alert_id LIMIT 1""", (typology,)).fetchone()[0]

    def test_pipeline_is_two_agents(self):
        audit = AuditLog(os.path.join(self.tmp, "s.jsonl"))
        layer = ToolLayer(self.conn, Policy(), audit)
        pipeline, _ = build_pipeline(layer, audit, self._alert_for("structuring"), Policy())
        names = [a.name for a in pipeline.sub_agents]
        self.assertEqual(names, ["investigator", "adjudicator"])
        self.assertEqual(len(pipeline.sub_agents[0].tools), 7)
        self.assertFalse(pipeline.sub_agents[1].tools)      # the decider has no tools

    def test_planted_structuring_is_escalated(self):
        audit = AuditLog(os.path.join(self.tmp, "a1.jsonl"))
        result = run_case(self.conn, Policy(), audit, self._alert_for("structuring"))
        self.assertIn(result.decision, ESCALATIONS)
        self.assertEqual(result.typology, "structuring")
        self.assertTrue(result.evidence_ok)
        self.assertTrue(result.numbers_ok)
        self.assertLessEqual(result.tool_calls, Policy().max_tool_calls)

    def test_cash_heavy_business_is_closed(self):
        alert = self.conn.execute(
            """SELECT a.alert_id FROM alerts a JOIN labels l ON l.alert_id = a.alert_id
                JOIN accounts ac ON ac.account_id = a.account_id
                JOIN customers c ON c.customer_id = ac.customer_id
                WHERE l.is_suspicious = 0 AND c.occupation IN
                      ('retail shop owner', 'restaurant owner', 'wholesale grocer', 'fuel station owner')
                ORDER BY a.alert_id LIMIT 1""").fetchone()[0]
        audit = AuditLog(os.path.join(self.tmp, "a2.jsonl"))
        result = run_case(self.conn, Policy(), audit, alert)
        self.assertEqual(result.decision, "close_false_positive")
        self.assertEqual(result.typology, "benign_explained")

    def test_audit_chain_survives_a_full_case(self):
        path = os.path.join(self.tmp, "a3.jsonl")
        run_case(self.conn, Policy(), AuditLog(path), self._alert_for("mule_pass_through"))
        ok, seq, message = verify(path)
        self.assertTrue(ok, message)

    def test_narrative_is_grounded_and_cites_transactions(self):
        audit = AuditLog(os.path.join(self.tmp, "a4.jsonl"))
        result = run_case(self.conn, Policy(), audit, self._alert_for("high_risk_jurisdiction"))
        self.assertTrue(result.numbers_ok, result.unsupported_numbers)
        self.assertTrue(all(i.startswith(("TXN", "ALT")) for i in result.evidence_ids))

    def test_hosted_model_is_wired_the_same_way(self):
        """The Gemini path builds the same pipeline; only the model object differs."""
        audit = AuditLog(os.path.join(self.tmp, "a5.jsonl"))
        layer = ToolLayer(self.conn, Policy(), audit)
        pipeline, guard = build_pipeline(layer, audit, self._alert_for("structuring"), Policy(),
                                         model="gemini-2.5-flash")
        self.assertNotIsInstance(pipeline.sub_agents[1].model, AdjudicatorLlm)
        self.assertEqual([a.name for a in pipeline.sub_agents], ["investigator", "adjudicator"])

    def test_a_broken_model_fails_closed(self):
        original = AdjudicatorLlm.generate_content_async

        async def boom(self, llm_request, stream=False):
            raise RuntimeError("provider timeout")
            yield  # pragma: no cover

        AdjudicatorLlm.generate_content_async = boom
        try:
            audit = AuditLog(os.path.join(self.tmp, "a6.jsonl"))
            result = run_case(self.conn, Policy(), audit, self._alert_for("structuring"))
        finally:
            AdjudicatorLlm.generate_content_async = original
        self.assertEqual(result.decision, "escalate_edd")
        self.assertTrue(any(o.startswith("fail_closed") for o in result.overrides))
