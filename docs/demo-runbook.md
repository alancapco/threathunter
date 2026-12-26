# Demo runbook — planned acceptance scenario

This is a target workflow, not a claim that these features are implemented.

1. Show source freshness, worker health and sandbox status. Generate a harmless login and test-file event. Confirm actual ingestion.
2. Replay explicitly labelled synthetic failed/successful logins followed by concentrated file reads. Let detection create alerts from events; never inject prewritten verdicts as live analysis.
3. Open a Tracecat case and the linked graph. Expand user -> session -> application -> file relations, restrict time window and inspect original evidence.
4. Load a pinned approved defensive skill. Ask whether other accounts show the same pattern. Show actual tool calls, failures and alternative benign explanations.
5. Create a request to revoke one test application session. Prove no action occurs before approval. Approve exact parameters, execute, then verify the old session fails.
6. Restore access with a newly authorized session (do not resurrect the revoked token). Show approval, execution and verification audit records.
7. Replay a legitimate approved batch export. Require contextual validation rather than automatic blocking.
8. Demonstrate model outage and tool timeout: ingestion/detection continue, unknown action outcome is investigated before retry, recordings are labelled.

Acceptance: replay idempotency, no fabricated event citations, every observed edge has evidence, hypotheses distinct from facts, unapproved actions denied, no real credentials or production data, one-click scenario reset limited to sandbox data.
