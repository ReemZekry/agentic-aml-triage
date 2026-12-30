# Agentic AML alert triage

Two agents investigate a transaction-monitoring alert. The **investigator** has the tools and
gathers the evidence. The **adjudicator** has no tools, so it cannot invent a transaction, and it
decides from the case file alone. Around both of them sit guardrails that check every figure
against what a tool actually returned, and a hash-chained audit log of every step.

```
alert      ALT0043-R-STRUCT-01
decision   escalate_sar  (structuring, confidence 0.86)
evidence   TXN0004986, TXN0004982, TXN0004980, TXN0004978, TXN0004979, TXN0004988
steps      6 tool calls, 14 ADK events, 168 ms

rationale
6 cash deposits just under the reporting threshold total 53704.95 against an expected monthly
volume of 2808.62 (19.1x). 91.3% of inflows leave within 48 hours across 3 senders, leaving 8.6%
behind; corroborated by volume 19.1x the expected profile, 47.7% of value to high-risk
jurisdictions, only 0.0% of outflows carry a document reference. ...

narrative
Between 2026-11-15T00:00:00 and 2026-12-15T00:00:00 the account processed 12 transactions: 6
credits totalling 53704.95 and 6 debits totalling 49060.49. Of 6 cash deposits, 6 fell just under
the reporting threshold and together came to 53704.95. ...
```

Two full cases, one escalated and one closed, are in docs/sample_cases.md.

## Where this sits in a bank

A monitoring system runs scenarios over the transaction stream all day: cash deposits just under the
reporting threshold, funds in and out within a day, a corridor the customer has never used. Every
scenario that fires becomes an **alert**. First-line triage gets the alert first and has minutes, not
hours, to decide whether it is explainable from the customer's file. What it cannot explain goes to a
second-line investigator, who can request documents, run enhanced due diligence and recommend a
suspicious activity report to the financial intelligence unit. What it closes, it closes **with a
written rationale**, because the closure gets examined later as closely as the escalation.

Three things about that queue shape this repo:

- the analyst is judged in both directions. A missed case is a regulatory finding. A queue nobody can
  clear is also a finding, and it buries the cases that matter;
- the decision has to be reconstructable months later, by someone who was not in the room;
- the customer is never told, so every step happens inside the bank.

### The economics, which is why this is a real problem and not a toy

Monitoring scenarios are deliberately wide, because a missed case is expensive. The cost is volume.
Capgemini's KYC and AML benchmark put the average false positive ratio of transaction monitoring at
92%: roughly twelve alerts reviewed for every one that becomes a case. Triage is where the analyst
hours go, and it is the part regulators now ask about, because a bank that files thousands of
low-value reports and misses the one that mattered has an effectiveness problem, not a volume problem.

This is why "escalate everything" is not the safe baseline it looks like. It is the failure mode the
queue already suffers from. It is also the first column of the measured results below: 100% recall,
and all 131 alerts handed to a human.

### The typologies the agent reasons over

Each one is a technique, not a pattern. The pattern is only interesting because of what the technique
is trying to get around.

| Typology | What it looks like in the data | The control it is built to get around | What a reviewer needs to see |
|---|---|---|---|
| **Structuring (smurfing)** | Cash deposits sized just under the reporting threshold, repeated across days or branches, summing to well above it | The currency transaction report. Splitting a deposit defeats a per-transaction threshold, which is why structuring is itself an offence, not just a symptom | Deposit sizes against the threshold, the branch spread, and the gap between the total and the customer's declared income |
| **Mule account, rapid pass-through** | Many small credits from unrelated people, wired out within a day or two, almost nothing left behind | The assumption that money rests in an account and can be traced through it. The account is a pipe, and the person is often a student or a recently opened customer | Fan-in count, residual balance, account age, and whether the outflows have any commercial purpose |
| **High-risk jurisdiction exposure** | A material share of value moving to or from a corridor the customer's stated business does not explain | Geographic risk controls, including the FATF call-for-action and grey lists and a bank's own country risk assessment | The corridor against the declared business, the counterparties, and the invoices behind the payments |
| **Dormant reactivation** | An account idle for months, then a burst far above its historic and expected volume | The trust that comes with account age. Bought or rented accounts are used exactly this way | The dormancy period, who reactivated it, and whether the customer still controls the account |
| **Round-amount layering** | Repeated large outbound transfers in round figures, no invoice or contract reference | Invoice-based plausibility. Round numbers with no paperwork are the signature of value being moved rather than paid | Memo and documentation quality, counterparty concentration, and whether the amounts match any contract |
| **Explained by the profile** | The activity that fired the rule matches the declared occupation, expected volume and counterparties | Nothing. This is the closure, and it needs the same evidence as an escalation | The profile comparison, the screening result, and a rationale a reviewer can defend in an exam |

The agent has a policy entry for each, and the investigator fetches the one the features point to, so
the case file carries the evidence standard the decision is then measured against.

### The rules it answers to

| Control | What it requires | How it shows up here |
|---|---|---|
| Risk-based approach (FATF Rec. 1) | Controls proportionate to risk, not one-size-fits-all | Thresholds and the decision policy are configuration, not model output |
| Customer due diligence (FATF Rec. 10) | Identify and verify the customer, the beneficial owner and the purpose of the relationship, then monitor activity against that understanding | The KYC profile the agent compares every case to: occupation, expected volume, source of funds, account age |
| Enhanced due diligence and PEPs (FATF Rec. 12) | Extra measures for politically exposed persons: senior sign-off, source of wealth and funds, closer monitoring. A PEP is a higher-risk customer, not an automatic refusal | A PEP match forces at least `escalate_edd`, whatever the model decided |
| Sanctions screening | A separate control from AML monitoring: named-list screening against UN, OFAC, EU and national lists, strict liability, no de-minimis threshold | A sanctions hit is a hard rule that overrides the model and forces `escalate_sar`. Screening is its own tool, not model judgement |
| Suspicious activity reporting (FATF Rec. 20). SAR in the US, STR in the UK and much of the EU | Report suspicion to the FIU, including attempted transactions, regardless of amount. In the US a bank SAR is due within 30 calendar days of detection and covers aggregates of $5,000 or more (31 CFR 1020.320) | The agent recommends `escalate_sar` with a case narrative. It never files: a human does |
| Currency transaction reporting | In the US, a report for currency transactions over $10,000 (31 CFR 1010.311) | The reporting threshold the structuring rules anchor to. It is one field in `policy.py`, because the level differs by jurisdiction |
| Tipping-off and confidentiality (FATF Rec. 21) | The customer must not be told a report was made | The narrative is an internal artefact. The agent has no channel to a customer and no tool that contacts one |
| Recordkeeping | Reconstruct who decided what, on what evidence, and when | The hash-chained audit log: one record per tool call, model turn, guardrail result and decision |

Egypt, where this was written, runs the same shape under a different statute: Anti-Money Laundering
Law No. 80 of 2002 established the Egyptian Money Laundering and Terrorist Financing Combating Unit at
the Central Bank of Egypt to receive suspicious transaction reports from financial and non-financial
institutions.

### Why not just put the alert in a prompt

Because four things in that table are legal records, not text.

1. **A figure in a case file is a statement.** "Around 180,000 across 14 deposits" when the data says
   47 deposits is a false statement in a document an examiner will read. So the tools compute every
   number and the model may only quote them.
2. **A closure has to be reproducible.** A prompt and a chat log do not reconstruct a decision two
   years later. An append-only, hash-chained record of every tool call does.
3. **Some rules are not judgement calls.** A sanctions hit is not something to weigh. Those live in
   deterministic code that overrides the model.
4. **The model is not accountable to a regulator.** A named human is. Everything here is built to hand
   that person a defensible file, not to replace them.

### Where these rules come from

Plain citations, so each one can be found and checked:

- FATF Recommendations (updated October 2025), Rec. 1, 10, 12, 20 and 21
- 31 CFR 1020.320, bank SARs: $5,000 aggregate, 30 calendar days from detection
- 31 CFR 1010.311, currency transaction reports over $10,000, and 31 CFR 1010.314, structuring
- Regulation (EU) 2024/1624, the EU AML Regulation that applies from 2027
- Central Bank of Egypt, Egyptian FIU page: EMLCU under Law No. 80 of 2002
- Capgemini KYC and AML Benchmark Study 2022, the 92% false positive figure

## The stack

Built on the toolchain fintech AI teams are hiring for now, not on a minimal-dependency ideal.

| Layer | What it is | Where |
|---|---|---|
| Language | Python 3.11 / 3.12, `pyproject.toml`, uv or pip | `pyproject.toml` |
| Agent framework | **Google ADK 2.x**: `SequentialAgent` over two `LlmAgent`s, `FunctionTool`s, `before_tool` / `after_model` callbacks, session state via `output_key` | `aml_triage/agents/` |
| Models | **Gemini 2.5 Flash** through ADK's model layer, plus a `BaseLlm` implementation so the same agents run offline with no key | `aml_triage/agents/local_models.py` |
| Tool protocol | **MCP** server exposing the seven case tools to any MCP client | `mcp_server.py` |
| Schemas | **Pydantic v2** (ADK's type system) plus a closed-set validator on the decision | `aml_triage/guardrails.py` |
| Data | SQLite (stdlib `sqlite3`): KYC, transactions, watchlist, prior cases, alerts, labels | `aml_triage/store.py` |
| UI | **Streamlit** reviewer console: queue, decision, guardrail results, audit trail | `app/streamlit_app.py` |
| CI | **GitHub Actions** matrix on 3.11 and 3.12: pytest, the eval, audit verification, the MCP tool list | `.github/workflows/ci.yml` |
| Observability | ADK's OpenTelemetry tracing plus an append-only hash-chained audit log per case | `aml_triage/audit.py` |
| Tests | **pytest**, 37 tests, offline | `tests/` |

The domain core (`features`, `rules`, `policy`, `store`, `decision`) has no framework imports. ADK
owns orchestration; if the team moves to LangGraph or Vertex AI Agent Engine, the core moves with
it unchanged.

## Running it with no API key

A reviewer who clones this and has no Gemini key must still see something real, so the model layer
is an interface, not a hard dependency. `aml_triage/agents/local_models.py` implements ADK's
`BaseLlm` twice: once as the investigator (follows the fixed evidence order) and once as the
adjudicator (applies the decision policy to the case file). With `--model local`, which is the
default:

- the real ADK `SequentialAgent` runs, with the real `FunctionTool`s and the real callbacks,
- the tool budget, the evidence check, the number check and the hash-chained audit all run,
- the numbers in the results table below are produced in about six seconds with no network.

So the offline path is not a mock of the pipeline; it is the pipeline with a deterministic model in
the model slot. `--model gemini-2.5-flash` swaps in Gemini and changes nothing else. The honest
limit: the committed numbers measure the pipeline and the guardrails, not Gemini's judgement. Run
`python -m evals.run_eval --model gemini-2.5-flash` to measure that.

## Architecture

```mermaid
flowchart TD
    Q[(Alert queue<br/>6 rules over 13k transactions)] --> P

    subgraph P[ADK SequentialAgent]
        direction TB
        I[investigator<br/>LlmAgent with 7 tools]
        A[adjudicator<br/>LlmAgent, no tools]
        I -->|case file via output_key| A
    end

    I --> T[Tool layer<br/>budget 8, masked ids]
    T --> D[(SQLite)]
    T -.->|every call| L[(Hash-chained<br/>audit log)]

    A --> G{Guardrails, as ADK callbacks}
    G -->|schema| G1[closed set of decisions]
    G -->|evidence| G2[cited ids must exist]
    G -->|numbers| G3[figures must come from a tool]
    G -->|hard rules| G4[sanctions forces escalate_sar]
    G -->|failure| G5[fail closed to escalate_edd]
    G --> R[Decision + narrative]
    R --> H[Human reviewer]
```

Splitting the two agents is the main structural control: the agent that gathers evidence cannot
decide, and the agent that decides cannot call a tool. A model that wants to cite a transaction it
never fetched has nowhere to get it.

## The guardrails, as ADK callbacks

| Control | ADK hook | Catches | Weakness |
|---|---|---|---|
| Tool budget (8) | `before_tool_callback` | runaway loops, cost blowups | a case that needs more evidence is cut off |
| Closed-set schema | `after_model_callback` | invented decisions and typologies, empty rationale | a well-formed but wrong answer passes |
| Evidence check | `after_model_callback` | cited transaction ids that do not exist | a real id that does not support the claim passes |
| Number grounding | `after_model_callback` | any figure in the narrative no tool returned | string comparison, not semantics |
| Hard rules | `after_model_callback` | a sanctions match closed as a false positive; a PEP closed outright | only as good as the list and the matcher |
| Fail closed | `after_model_callback`, `on_model_error` | model error, transport error, unparseable reply | costs recall: every failure becomes a review |
| Hash-chained audit | `AuditLog` in the tool layer and callbacks | an edited or deleted record after the fact | proves integrity, not correctness |
| Human review | process | everything above | needs a person |

## Measured results

`python -m evals.run_eval`, 131 alerts, 53 of them genuinely suspicious, same seed every time:

| metric | escalate everything | severity high only | agent |
|---|---|---|---|
| alerts escalated | 100% | 66% | **39%** |
| precision | 0.41 | 0.33 | **0.98** |
| recall | 1.00 | 0.55 | **0.94** |
| false positive rate | 1.00 | 0.74 | **0.01** |
| alerts closed | 0 | 44 | **80** |

| guardrail | result |
|---|---|
| evidence citations valid | 100% |
| narrative figures traceable to a tool | 100% |
| schema valid | 100% |
| mean tool calls per case | 6.0 of 8 |
| mean ADK events per case | 14 |
| mean wall clock per case | 37 ms, local model |
| audit records, chain verified | 1,310 |

Recall by typology: structuring 100%, high-risk jurisdiction 100%, dormant reactivation 100%,
round-amount layering 100%, mule pass-through 81%.

The four disagreements with ground truth are the interesting part:

- **3 false negatives.** Mules that fan in from a dozen individuals and consolidate to one company,
  with plausible invoice memos and a normal corridor. Nothing in the per-account features is
  corroborating, so the policy closes them. Only the network shape gives them away, and this agent
  does not look at network shape.
- **1 false positive.** An importer whose invoice references are written as `PO-44113` instead of
  the word "invoice". The memo keyword check does not recognise the convention, so a documented
  trade flow looks undocumented and gets escalated.

## Quick start

Python 3.10+. No API key needed for anything below.

Clone the repo, then:

```bash
pip install -e ".[ui]"            # or: uv pip install -e ".[ui]"

python -m aml_triage build-db --db data/bank.db     # 180 customers, 13k transactions, 131 alerts
python -m aml_triage alerts --db data/bank.db       # the queue
python -m aml_triage investigate --db data/bank.db --alert-id ALT0043-R-STRUCT-01
python -m aml_triage run --db data/bank.db --limit 20 --out results.json
python -m aml_triage verify-audit --audit audit.jsonl
python -m evals.run_eval                            # the table above
```

## With Gemini

```bash
export GOOGLE_API_KEY=...        # or GOOGLE_GENAI_USE_VERTEXAI=true with a GCP project
python -m aml_triage investigate --db data/bank.db --alert-id ALT0043-R-STRUCT-01 \
    --model gemini-2.5-flash
python -m evals.run_eval --model gemini-2.5-flash
```

Same agents, same tools, same callbacks, same audit. Only the model object changes.

## As an MCP server

```bash
AML_DB=data/bank.db python mcp_server.py       # stdio
```

Seven read-only tools over MCP: `get_alert`, `get_customer`, `compute_features`,
`list_transactions`, `screen_counterparties`, `get_prior_cases`, `get_policy`. Any MCP client can
read the queue. An ADK agent can consume them over the protocol instead of importing them:

```python
from google.adk.tools.mcp_tool import McpToolset, StdioConnectionParams
toolset = McpToolset(connection_params=StdioConnectionParams(
    server_params=StdioServerParameters(command="python", args=["mcp_server.py"])))
```

## Reviewer console

```bash
streamlit run app/streamlit_app.py
```

Queue on the left, one case in full on the right: decision, rationale, narrative, evidence ids,
which guardrails passed, and the audit records for that case with the chain verified. Runs on the
local model, so it opens without a key.

## What is on disk

Everything runs on one machine. No container, no cloud project, no deploy step, no service to keep
alive: the bank is one SQLite file under `data/`, the audit trail is one JSONL file, and nothing
leaves the machine. Delete `data/` and `audit.jsonl` to start clean. The reviewer console runs on
`localhost:8501` when you want to click through cases instead of reading CLI output.

## Tests

```bash
pytest -q        # 37 tests, offline, no key
```

They cover the feature maths, each rule's firing condition, number grounding, evidence validation,
the sanctions and PEP overrides, fail-closed behaviour when a model raises, the tool budget, masked
account ids, name-screening false positives, audit tamper detection, the two-agent structure (the
adjudicator has no tools), the Gemini wiring, and the MCP server's tool list.

## Limitations

- **The data is synthetic and the labels encode a policy.** This measures whether the pipeline does
  what the policy says. It says nothing about whether the policy is right.
- **Memo keyword matching is brittle.** The false positive above is exactly that.
- **No network features.** Fan-in, fan-out and shared-counterparty graphs are where consolidated
  mules show up. Not implemented, and the three false negatives are the cost.
- **No beneficial ownership.** The synthetic bank has individuals and businesses, not ownership
  chains. CDD at the level FATF Rec. 10 asks for (who actually owns and controls this company) is out
  of scope here, and it is where a good share of real cases are decided.
- **Name screening is not a sanctions engine.** Normalised string similarity with a threshold and an
  alias list. Real screening needs transliteration, date of birth, country and list versioning.
- **Number grounding is a string comparison.** It proves a figure came from a tool, not that it
  belongs in that sentence.
- **The high-risk jurisdiction list is illustrative.** In production it is loaded from your
  jurisdiction's official sources and reviewed on a schedule.
- **The committed numbers come from the local model.** Gemini will score differently, in both
  directions. That is what the harness is for.
- **Not a compliance system.** A decision here is a recommendation for a human reviewer. Nothing in
  this repo files a report, blocks an account or talks to a regulator.

## Repo layout

```
aml_triage/policy.py           thresholds, typology library, the agents' limits
aml_triage/features.py         deterministic aggregates (the only citable numbers)
aml_triage/rules.py            the six monitoring rules that build the queue
aml_triage/generator.py        the synthetic bank and its planted typologies
aml_triage/tools.py            the seven tools, the budget, masked ids, audit per call
aml_triage/decision.py         the decision policy the local adjudicator applies
aml_triage/guardrails.py       schema, evidence, number and hard-rule checks
aml_triage/audit.py            hash-chained audit log and its verifier
aml_triage/agents/             the ADK layer: tools, callbacks, local models, pipeline
aml_triage/cli.py              build-db, alerts, investigate, run, verify-audit
mcp_server.py                  the same tools over MCP
app/streamlit_app.py           reviewer console
evals/run_eval.py              baselines, metrics, per-typology recall
tests/                         37 offline tests
docs/sample_cases.md           two cases, generated, not hand-written
```

## License

MIT
