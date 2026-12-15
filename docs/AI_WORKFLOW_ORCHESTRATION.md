# Lightweight AI workflow orchestration

Trade Signal Lab now has a small durable workflow graph in `backend/agent_orchestrator.py`.
It borrows the useful LangGraph concepts (explicit state, ordered transitions, durable
checkpoints, terminal states, and human approval) without adding a second agent runtime,
a heavyweight dependency, or another model to the constrained Blitz process.

## Workflow

`data_fetch → candle_validation → engine_inference → strategy_evaluation → signal_fusion → risk_gate → awaiting_approval`

Each transition is persisted in the existing `ai_learning.sqlite3` journal and emits a
small AG-UI-shaped event (`RUN_STARTED`, `STEP_FINISHED`, `APPROVAL_GRANTED`,
`APPROVAL_REJECTED`, `RUN_BLOCKED`, `RUN_ERROR`, or `RUN_FINISHED`). The authenticated backend exposes start/list/detail/step/approval routes under
`/ai/supervisor/workflows`. The current Local AI tool catalog exposes recent workflow
progress through the read-only `get_analysis_workflow_status` tool. Each route uses the
existing `X-Admin-Token` check.

## Boundaries

- This graph records and coordinates analysis progress; it does not fetch broker data,
  run models, submit orders, change strategy weights, or alter account settings.
- The workflow endpoints expose explicit step transitions; the current Android analysis
  workbench has a separate progress rail driven by completed fetch/indicator/model/save
  operations. The two progress sources are not yet connected end-to-end.
- The approval gate is explicit. Demo workflow completion requires an approval decision.
- Real-account workflows cannot be approved through this graph. Real execution remains
  disabled and is not reachable from this module.
- Demo and Real runs are tagged separately. The graph stores only account mode,
  instrument, timeframe, stage, status, timestamps, and revision; no credentials,
  balances, account IDs, candles, or raw AI prompts.
- Supported timeframes are restricted to 1m, 5m, 15m, 30m, 1h, and 4h.

## How the referenced projects are used

- **LangGraph:** lightweight state-machine/checkpoint pattern, not the LangGraph package.
- **MCP:** the existing Local AI function-tool boundary remains the first tool surface;
  hosting and deployment remain outside the analysis workflow and are handled as a final delivery stage.
- **AG-UI:** progress event shape is adopted for client integration; this phase does not
  claim a live AG-UI SSE/WebSocket transport.
- **OpenBot:** approval and audit principles only; the full multi-service stack is not
  deployed.
- **CopilotKit / CrewAI:** deferred; neither is required for this server-side foundation.

## Verification

GitHub Actions backend regression discovers the state-machine and authenticated API tests in
`backend/test_agent_orchestrator.py` and `backend/test_agent_orchestrator_api.py`. No new Python
runtime dependency is required. Android now shows a six-stage progress rail based on the
actual analysis operations. The durable workflow graph and that visual rail remain separate
until a backend event consumer is connected and verified against the deployed Blitz app.


## Central AI controller (added in this revision)

`backend/central_ai_controller.py` is the coordination layer exposed to the server-local AI through
`get_central_ai_controller_status` and `create_demo_learning_proposal`. It reads the eight-engine
and six-strategy versioned stores, Demo-only closed-trade attribution, and pending approval records.
It can prepare a versioned strategy-parameter proposal only when the existing evidence gates qualify:
minimum closed-trade count and observation period, comparable currency, positive net expectancy,
profit factor, win rate, drawdown, and multiple instrument/timeframe cohorts. It does not apply a
proposal, alter engine weights, mix Real evidence into learning, or submit broker orders. All eight
engines remain enabled; engine tuning is held until sufficient resolved forward-forecast evidence
supports a separately reviewed proposal.

The Android AnalysisWorkbench now starts a durable workflow when a research analysis begins and
advances the workflow only after the corresponding data/indicator/combined-consensus calls return.
The existing combined consensus endpoint currently runs engine and strategy ensembles together, so
those internal stages are recorded after that combined call returns; this is not a live per-engine
stream. The workflow's final approval is an analysis-workflow acknowledgement only, never trading
authorization. Real execution remains disabled.


## Existing approval workflow reuse and Android control-plane card

The central controller is intentionally read-only. It exposes all eight engine
configurations and comparable, resolved Demo forward-forecast evidence alongside
the six strategy families and closed cost-inclusive Demo evidence. The Local AI
system prompt explicitly directs it to consult this controller before discussing
engine/strategy tuning.

Proposal creation, review, and application continue through the repository's
existing authenticated endpoints:
- `POST /ai/supervisor/optimization/proposals`
- `GET /ai/supervisor/optimization/proposals/pending`
- `POST /ai/supervisor/optimization/decision`

This preserves the established atomic/compensating rollback path, revision checks,
Demo evidence qualification, audit events, and the existing Android approval UI.
No parallel proposal or approval subsystem is introduced.

The Android Performance screen now loads
`GET /ai/supervisor/central-controller` and displays the central coordinator,
engine/strategy revisions, resolved Demo forecast sample count, and pending
learning approvals. Approval buttons remain in the existing Notifications/
Performance proposal surfaces. Workflow acknowledgement remains separate from
learning proposal approval and from broker trade approval.


## Central controller in the actual inference path

The authenticated `POST /research/eight-engine-strategy-consensus` endpoint now
delegates to `central_ai_controller.run_research_analysis`. The controller loads
the revisioned engine and strategy configurations, passes the same closed-candle
window and engine configuration into the sequential eight-engine runtime, evaluates
the six strategies against that same window, records forward-forecast observations,
and fuses the two reports fail-closed. The response includes the controller name,
configuration revisions, ensemble counts, and explicit research-only/no-broker
execution metadata. The local AI's central-controller status tool remains read-only;
configuration changes continue through the established explicit-approval API.
