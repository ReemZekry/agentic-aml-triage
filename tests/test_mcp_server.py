"""The MCP server exposes the same tools the ADK agents use."""
import asyncio
import os
import tempfile
import unittest

from aml_triage.generator import build_database
from aml_triage.policy import Policy
from aml_triage.store import connect


class TestMcpServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        db = os.path.join(tmp, "bank.db")
        build_database(connect(db), Policy())
        os.environ["AML_DB"] = db
        os.environ["AML_MCP_AUDIT"] = os.path.join(tmp, "mcp.jsonl")
        import importlib
        import mcp_server
        cls.server = importlib.reload(mcp_server).server

    def test_all_tools_are_listed(self):
        tools = asyncio.run(self.server.list_tools())
        names = {t.name for t in tools}
        self.assertEqual(names, {"get_alert", "get_customer", "compute_features",
                                 "list_transactions", "screen_counterparties",
                                 "get_prior_cases", "get_policy"})

    def test_a_tool_answers_over_mcp(self):
        result = asyncio.run(self.server.call_tool("get_policy", {"typology_id": "structuring"}))
        text = str(result)
        self.assertIn("structuring", text)
