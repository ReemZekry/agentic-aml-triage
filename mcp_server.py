"""Expose the bank's case tools over the Model Context Protocol.

    python mcp_server.py            # stdio transport, the one MCP clients expect

Any MCP client (Claude Desktop, Cursor, an ADK agent through McpToolset) can then read
the same alert queue and the same deterministic features this repo's agents use. The
tools are read-only and account ids stay masked.

Point it at a database with AML_DB, for example:

    AML_DB=data/bank.db python mcp_server.py

ADK wiring, if you want the agent to consume these tools over MCP instead of importing
them as functions:

    from google.adk.tools.mcp_tool import McpToolset, StdioConnectionParams
    toolset = McpToolset(connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(command="python", args=["mcp_server.py"])))
"""
from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer

from aml_triage.audit import AuditLog
from aml_triage.policy import Policy
from aml_triage.store import connect
from aml_triage.tools import BudgetExceeded, ToolLayer

DB_PATH = os.environ.get("AML_DB", "data/bank.db")
AUDIT_PATH = os.environ.get("AML_MCP_AUDIT", "mcp_audit.jsonl")

server = MCPServer(
    name="aml-triage-bank",
    version="0.1.0",
    instructions=(
        "Read-only access to a synthetic bank used for AML alert triage: alerts, KYC profiles, "
        "deterministic typology features, transactions, watchlist screening and prior cases. "
        "Account ids are masked. Every call is written to an audit log."
    ),
)

_layer: ToolLayer | None = None


def layer() -> ToolLayer:
    global _layer
    if _layer is None:
        _layer = ToolLayer(connect(DB_PATH), Policy(), AuditLog(AUDIT_PATH), max_calls=100_000)
    return _layer


def _call(name: str, args: dict) -> dict:
    try:
        result = layer().call(name, args)
    except BudgetExceeded:                     # pragma: no cover - generous ceiling
        return {"error": "tool budget exhausted"}
    return result.data if result.ok else {"error": result.error}


@server.tool()
def get_alert(alert_id: str) -> dict:
    """Read one alert from the monitoring queue by id, for example ALT0043-R-STRUCT-01."""
    return _call("get_alert", {"alert_id": alert_id})


@server.tool()
def get_customer(account_id: str) -> dict:
    """Read the KYC profile behind a masked account id."""
    return _call("get_customer", {"account_id": account_id})


@server.tool()
def compute_features(account_id: str, window_start: str, window_end: str) -> dict:
    """Deterministic typology features for one account and window: cash deposits, near-threshold
    counts, pass-through ratio, velocity against the expected profile, high-risk share."""
    return _call("compute_features", {"account_id": account_id, "window_start": window_start,
                                      "window_end": window_end})


@server.tool()
def list_transactions(account_id: str, window_start: str, window_end: str,
                      direction: str = "", channel: str = "", limit: int = 8) -> dict:
    """The largest transactions in a window, with the ids used as evidence."""
    args = {"account_id": account_id, "window_start": window_start, "window_end": window_end,
            "limit": limit}
    if direction:
        args["direction"] = direction
    if channel:
        args["channel"] = channel
    return _call("list_transactions", args)


@server.tool()
def screen_counterparties(account_id: str, window_start: str, window_end: str) -> dict:
    """Screen an account's counterparties against the sanctions, PEP and adverse-media lists."""
    return _call("screen_counterparties", {"account_id": account_id,
                                           "window_start": window_start,
                                           "window_end": window_end})


@server.tool()
def get_prior_cases(customer_id: str) -> dict:
    """Earlier alerts and dispositions for a customer."""
    return _call("get_prior_cases", {"customer_id": customer_id})


@server.tool()
def get_policy(typology_id: str) -> dict:
    """The policy definition of a typology and the evidence required to escalate on it."""
    return _call("get_policy", {"typology_id": typology_id})


if __name__ == "__main__":
    server.run("stdio")
