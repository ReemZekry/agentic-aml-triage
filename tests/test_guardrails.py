"""The guardrails are the product. These tests are the reason to trust them."""
import os
import tempfile
import unittest

from aml_triage.audit import AuditLog, verify
from aml_triage.guardrails import (allowed_numbers, apply_hard_rules, check_numbers,
                                   extract_json, fail_closed, validate_evidence,
                                   validate_schema)
from aml_triage.policy import Policy
from aml_triage.store import connect
from aml_triage.generator import build_database
from aml_triage.tools import BudgetExceeded, ToolLayer, is_match, name_similarity


def _bank():
    tmp = tempfile.mkdtemp()
    conn = connect(os.path.join(tmp, "bank.db"))
    build_database(conn, Policy())
    audit = AuditLog(os.path.join(tmp, "audit.jsonl"))
    return conn, audit


def _first_alert(conn, rule_id=None):
    sql = "SELECT alert_id FROM alerts"
    params = ()
    if rule_id:
        sql += " WHERE rule_id = ?"
        params = (rule_id,)
    return conn.execute(sql + " ORDER BY alert_id LIMIT 1", params).fetchone()[0]


class TestNumbers(unittest.TestCase):
    def test_grounded_number_passes(self):
        allowed = allowed_numbers({"inflow_total": 12345.67, "ratio": 0.87})
        self.assertEqual(check_numbers("inflows of 12345.67 and a ratio of 87%", allowed), [])

    def test_hallucinated_number_is_caught(self):
        allowed = allowed_numbers({"inflow_total": 12345.67})
        self.assertEqual(check_numbers("inflows of 99999.00", allowed), ["99999.00"])

    def test_identifiers_and_dates_are_not_numbers(self):
        allowed = allowed_numbers({"inflow_total": 1.0})
        self.assertEqual(check_numbers("see TXN0000123 on 2026-11-15T00:00:00", allowed), [])

    def test_rounding_to_the_written_precision_is_tolerated(self):
        allowed = allowed_numbers({"x": 12345.6789, "ratio": 0.08648})
        self.assertEqual(check_numbers("about 12345.68 and 8.6%", allowed), [])


class TestSchemaAndEvidence(unittest.TestCase):
    def _final(self, **over):
        base = {"decision": "close_false_positive", "typology": "benign_explained",
                "confidence": 0.8, "evidence_ids": ["TXN0000001"], "rationale": "r",
                "narrative": "n"}
        base.update(over)
        return base

    def test_closed_set_is_enforced(self):
        self.assertEqual(validate_schema(self._final()), [])
        self.assertTrue(validate_schema(self._final(decision="do_nothing")))
        self.assertTrue(validate_schema(self._final(typology="vibes")))
        self.assertTrue(validate_schema(self._final(evidence_ids=[])))

    def test_fabricated_evidence_is_dropped(self):
        final = self._final(evidence_ids=["TXN9999999"])
        bad = validate_evidence(final, {"TXN0000001"})
        self.assertEqual(bad, ["TXN9999999"])
        self.assertEqual(final["evidence_ids"], ["TXN0000001"])

    def test_real_evidence_is_kept(self):
        final = self._final(evidence_ids=["TXN0000001"])
        self.assertEqual(validate_evidence(final, {"TXN0000001"}), [])


class TestHardRules(unittest.TestCase):
    def test_sanctions_match_overrides_a_close(self):
        final = {"decision": "close_false_positive", "rationale": "clean"}
        overrides = apply_hard_rules(
            final, [{"list_type": "sanctions", "counterparty_name": "X", "list_entry": "Y"}])
        self.assertEqual(final["decision"], "escalate_sar")
        self.assertIn("hard_rule_sanctions_match", overrides)

    def test_pep_match_forces_at_least_edd(self):
        final = {"decision": "close_false_positive", "rationale": "clean"}
        overrides = apply_hard_rules(
            final, [{"list_type": "pep", "counterparty_name": "X", "list_entry": "Y"}])
        self.assertEqual(final["decision"], "escalate_edd")
        self.assertIn("hard_rule_pep_match", overrides)

    def test_adverse_media_alone_changes_nothing(self):
        final = {"decision": "close_false_positive", "rationale": "clean"}
        overrides = apply_hard_rules(
            final, [{"list_type": "adverse_media", "counterparty_name": "X", "list_entry": "Y"}])
        self.assertEqual(final["decision"], "close_false_positive")
        self.assertEqual(overrides, [])

    def test_fail_closed_is_an_escalation(self):
        final = fail_closed("ALT0001", "model timeout")
        self.assertEqual(final["decision"], "escalate_edd")
        self.assertEqual(validate_schema(final), [])


class TestToolLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn, _ = _bank()

    def test_budget_is_enforced(self):
        audit = AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
        tools = ToolLayer(self.conn, Policy(), audit, max_calls=2)
        alert = _first_alert(self.conn)
        tools.call("get_alert", {"alert_id": alert})
        tools.call("get_alert", {"alert_id": alert})
        with self.assertRaises(BudgetExceeded):
            tools.call("get_alert", {"alert_id": alert})

    def test_unknown_tool_is_refused(self):
        audit = AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
        tools = ToolLayer(self.conn, Policy(), audit)
        result = tools.call("read_all_transactions", {})
        self.assertFalse(result.ok)
        self.assertIn("unknown tool", result.error)

    def test_raw_account_numbers_are_refused(self):
        audit = AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
        tools = ToolLayer(self.conn, Policy(), audit)
        account = self.conn.execute("SELECT account_id FROM accounts LIMIT 1").fetchone()[0]
        with self.assertRaises(Exception):
            tools._resolve_account(account)


class TestScreening(unittest.TestCase):
    def test_alias_matches(self):
        self.assertTrue(is_match("Al-Rashid Trading FZE", "AL RASHID TRADING F Z E"))

    def test_different_party_does_not_match(self):
        self.assertFalse(is_match("Rashid Trading Co", "Al-Rashid Trading FZE"))

    def test_unrelated_names_do_not_match(self):
        self.assertFalse(is_match("Delta Foods", "Caspian Minerals FZE"))


class TestAudit(unittest.TestCase):
    def test_chain_verifies_and_detects_tampering(self):
        path = os.path.join(tempfile.mkdtemp(), "audit.jsonl")
        log = AuditLog(path)
        for i in range(5):
            log.append("event", {"i": i})
        ok, _, _ = verify(path)
        self.assertTrue(ok)

        with open(path) as fh:
            lines = fh.readlines()
        lines[2] = lines[2].replace('"i": 2', '"i": 99')
        with open(path, "w") as fh:
            fh.writelines(lines)
        ok, seq, _ = verify(path)
        self.assertFalse(ok)
        self.assertEqual(seq, 3)


class TestJsonExtraction(unittest.TestCase):
    def test_fences_and_prose(self):
        self.assertEqual(extract_json('```json\n{"decision": "x"}\n```')["decision"], "x")
        self.assertEqual(extract_json('Here you go: {"tool": "get_alert"} done')["tool"], "get_alert")

    def test_garbage_raises(self):
        with self.assertRaises(ValueError):
            extract_json("no json here")
