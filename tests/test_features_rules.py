"""Feature maths and rule firing, on a hand-built account so the numbers are checkable by eye."""
import dataclasses
import unittest

from aml_triage.features import compute_features
from aml_triage.policy import Policy
from aml_triage.rules import RULES_BY_ID
from aml_triage.store import connect

START = "2026-11-15T00:00:00"
END = "2026-12-15T00:00:00"


def mini_bank(transactions, expected_volume=3000.0, occupation="salaried employee",
              opened="2026-01-10"):
    conn = connect(":memory:")
    conn.execute("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 ("C1", "Test Customer", "individual", "EG", occupation, opened, "low",
                  expected_volume, 12, 0, "salary"))
    conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?)",
                 ("AC1", "C1", "current", opened, "active"))
    for i, (ts, direction, amount, channel, cp, memo) in enumerate(transactions, start=1):
        conn.execute("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (f"TXN{i:04d}", "AC1", ts, direction, amount, "USD", channel, cp, "AC9", "EG", memo))
    return conn


class TestFeatures(unittest.TestCase):
    def test_near_threshold_counting(self):
        conn = mini_bank([
            (START, "in", 9_500, "cash_deposit", "branch", "cash"),
            ("2026-11-20T00:00:00", "in", 9_900, "cash_deposit", "branch", "cash"),
            ("2026-11-25T00:00:00", "in", 12_000, "cash_deposit", "branch", "cash"),   # above threshold
            ("2026-11-26T00:00:00", "in", 5_000, "cash_deposit", "branch", "cash"),    # too small
        ])
        f = compute_features(conn, "AC1", START, END, Policy())
        self.assertEqual(f.near_threshold_count, 2)
        self.assertEqual(f.near_threshold_total, 19_400)
        self.assertEqual(f.largest_cash_deposit, 12_000)

    def test_pass_through_ratio(self):
        conn = mini_bank([
            ("2026-11-16T09:00:00", "in", 10_000, "wire", "a", "transfer"),
            ("2026-11-16T20:00:00", "out", 9_500, "wire", "b", "transfer"),   # within 48h
            ("2026-11-18T09:00:00", "in", 10_000, "wire", "c", "transfer"),
            ("2026-11-27T09:00:00", "out", 9_000, "wire", "d", "transfer"),   # 9 days later
        ])
        f = compute_features(conn, "AC1", START, END, Policy())
        self.assertAlmostEqual(f.pass_through_ratio, 0.475, places=3)
        self.assertAlmostEqual(f.residual_ratio, 0.075, places=3)

    def test_velocity_uses_expected_volume(self):
        conn = mini_bank([(START, "in", 30_000, "ach", "employer", "salary")], expected_volume=3000.0)
        f = compute_features(conn, "AC1", START, END, Policy())
        self.assertAlmostEqual(f.velocity_multiple, 10.0, places=2)

    def test_documented_share(self):
        conn = mini_bank([
            ("2026-11-16T09:00:00", "out", 1_000, "ach", "supplier", "supplier invoice 42"),
            ("2026-11-17T09:00:00", "out", 1_000, "ach", "x", ""),
        ])
        f = compute_features(conn, "AC1", START, END, Policy())
        self.assertAlmostEqual(f.documented_outflow_share, 0.5, places=3)


class TestRules(unittest.TestCase):
    def _features(self, **overrides):
        conn = mini_bank([(START, "in", 1.0, "ach", "x", "")])
        f = compute_features(conn, "AC1", START, END, Policy())
        return dataclasses.replace(f, **overrides)

    def test_structuring_rule_needs_three_deposits(self):
        rule = RULES_BY_ID["R-STRUCT-01"]
        self.assertFalse(rule.fires(self._features(near_threshold_count=2), Policy()))
        self.assertTrue(rule.fires(self._features(near_threshold_count=3), Policy()))

    def test_pass_through_rule_needs_low_residual(self):
        rule = RULES_BY_ID["R-PASSTHRU-01"]
        self.assertTrue(rule.fires(self._features(outflow_count=4, pass_through_ratio=0.8,
                                                 residual_ratio=0.05), Policy()))
        self.assertFalse(rule.fires(self._features(outflow_count=4, pass_through_ratio=0.8,
                                                  residual_ratio=0.4), Policy()))

    def test_round_amount_rule(self):
        rule = RULES_BY_ID["R-ROUND-01"]
        self.assertTrue(rule.fires(self._features(round_amount_count=5, round_amount_share=0.6), Policy()))
        self.assertFalse(rule.fires(self._features(round_amount_count=5, round_amount_share=0.3), Policy()))

    def test_dormant_rule_needs_volume(self):
        rule = RULES_BY_ID["R-DORMANT-01"]
        self.assertFalse(rule.fires(self._features(dormant_days=120, txn_count=6,
                                                   velocity_multiple=1.0), Policy()))
        self.assertTrue(rule.fires(self._features(dormant_days=120, txn_count=6,
                                                  velocity_multiple=2.5), Policy()))
