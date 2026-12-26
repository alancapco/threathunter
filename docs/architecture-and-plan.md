# ThreatHunter — architecture and implementation baseline

Status: preparation, not a completed SOC. Consolidated from the design conversation on 2026-12-20; not copied from pre-existing documents. Target repository is independent of Clicky.

## UI reference — confirmed by Alan
Reference project: /Users/alanyoung/Orico/code/capco/wealth-workbench (read-only reference, do not modify).
Inspected frontend/app/globals.css and frontend/app/relationships/page.tsx. Reuse the visual language: neutral monochrome Capco palette, Inter/system sans-serif, semantic theme tokens, restrained borders, 0.5rem corner radius, light/dark themes, clear feature headings and modular panels. Preserve explicit empty/unavailable states rather than fabricating sample results. Adapt the shell to SOC navigation and the graph/timeline/evidence investigation layout; reference styling does not mean copying business logic or credentials. Use severity colors sparingly with text/icon labels; do not rely on color alone. Actual rendered reference has not yet been visually inspected.

## Decisions
- Tracecat is the workflow and case system of record. Integrate via verified APIs/adapters, never by writing its internal tables.
- PostgreSQL is the SOC event, entity, relationship, evidence, outbox and audit store. Separate databases and users for SOC, Tracecat and Temporal; compatibility must be checked before sharing an instance.
- React/TypeScript investigation canvas, Cytoscape.js graph and ECharts timeline/dashboard. FastAPI service and bounded parameterized investigation tools.
- No mandatory Wazuh, Neo4j, Elasticsearch, Redis or Kafka in the MVP. Wazuh remains an optional telemetry adapter, not a silent replacement of its upstream indexing dependencies.
- Tracecat licensing and API compatibility must be reviewed against a pinned release. Its enterprise features must not be assumed available in community edition or bypassed.

## Data flow
Collectors / explicitly labelled synthetic replay -> ingest API -> PostgreSQL -> detection/correlation worker -> transactional outbox -> Tracecat case/workflow -> investigation canvas -> independent approval/executor -> sandbox target -> verification event.

## Data and analysis
Typed event fields plus JSONB payload, UTC event and ingestion times, parser/rule versions and replay IDs. Independent deduplication keys avoid assuming global uniqueness on a time-partitioned table. Entity identities are scoped to source; shared IP or matching display name does not imply identity. Relations distinguish observed facts, rule-derived assertions and unverified hypotheses; every factual relationship links to source evidence.

Native partitions, BRIN/B-tree, full-text and pg_trgm first. pg_stat_statements for performance; pgvector optional for approved skill discovery, never as proof of malicious activity. pg_partman/pg_cron optional after compatibility testing. Bootstrap has a DEFAULT partition only: design dated partition maintenance and data migration before scale-up.

Bound graph queries by time, depth (maximum three), nodes (initial 200) and edges (initial 500). Show truncation explicitly. Detection supports repeatable result keys, configurable correlation windows and late-arriving events. Task execution uses leases and retry/dead-letter handling; NOTIFY is only a wake-up hint. Outbox delivery is at least once with receiver idempotency, not cross-service exactly once.

## LLM configuration — confirmed by Alan
All project LLM calls must use an OpenAI-compatible interface configured by LLM_BASE_URL, LLM_API_KEY and LLM_MODEL. No provider-specific Anthropic SDK path or hard-coded model names. Initial wire contract: Chat Completions; do not assume Responses API compatibility. .env.example defines configuration names without real credentials or a default destination. Existing .env database credentials must be preserved.

Trusted backend reads the key; frontend may display masked configuration metadata but cannot retrieve the secret. Never inject LLM credentials into sbx. Tracecat must use the same approved endpoint/model through a verified provider configuration or a restricted backend gateway, with no silent fallback to an external provider. Integration pending; configuration template is not a functioning model adapter.

Require an administrator-approved HTTPS endpoint (explicit development exception for loopback or Docker host-local endpoints), reject embedded URL credentials, restrict destination changes and redirects, and do not accept arbitrary per-request endpoint URLs. A container's localhost is not the host; host-local providers need an explicitly configured reachable address, not automatic URL rewriting. Test text completion, tool calling, streaming and structured output separately; do not assume compatibility from branding. Unsupported tools fail explicitly; no simulated executions. Apply timeouts, bounded retries and usage budgets; absent usage data is unknown, not zero. Optional embeddings have separate BASE_URL/API_KEY/MODEL fields and remain disabled until configured and dimension/version compatibility is verified.

Sandbox purpose: isolate test applications, benign event generation and approved response verification; not core orchestration, DB storage or a default home for LLM credentials. Current empty sandbox requires artifact transfer and independent action allowlisting before it can execute SOC demo scenarios. No arbitrary model-issued sbx exec.

## Skills and AI
Curate 3–5 defensive SKILL.md packs, pin sources, review scripts, record licenses and adaptation differences. Community Anthropic-Cybersecurity-Skills is not an official Anthropic product. OpenAI threat modeling/security best practices are AppSec workflows, not automatic SOC telemetry integrations. Anthropic security-guidance is development-time tooling. Confirm current upstream distribution before installation. No third-party skills installed yet.

AI suggests hypotheses and actions through restricted tools. It receives neither administrator DB access nor response credentials. Evidence verification is deterministic wherever possible; model agreement alone is not validation.

## Response and security
Independent action request -> approve/reject -> execute -> verify -> recover/compensate state machine. Approval binds exact target, parameters, version and expiration. Recheck at execution. Resolve unknown remote outcomes before retrying. Only a synthetic application's session is revoked in the MVP; never isolate the developer host.

Separate migration/runtime/query/executor roles; authorization and RLS tests before any multi-user exposure. Ordinary services cannot edit audit history, but DB administrators can: append-only tables are not tamper-proof evidence. Do not expose DB/admin interfaces to the internet. Back up and test restoration; configure retention together with evidence dependencies.

## Current preparation
compose.yaml defines a localhost-only PostgreSQL 17 service, named data volume, health check and basic resource caps. db/init/001_bootstrap.sql creates initial events/entities/relations/evidence/outbox structures and pg_trgm/pg_stat_statements. .env is locally generated and ignored by Git. This is not a production migration or permission model.

Docker Sandboxes is available through the standalone sbx command, not the removed docker sandbox command. An isolated shell sandbox is requested without workspace mounts, shared skills, MCP connections or injected secrets, and with a deny-all network rule. Effective isolation must be tested; network deny policy is not equivalent to proof of an air gap. Do not change global sandbox policies or attach host Docker sockets.

## Delivery stages
1. Validate pinned Tracecat deployment/API and DB compatibility; freeze event/action contracts.
2. Implement ingest/replay, deduplication, detection and evidence-linked graph APIs.
3. Build investigation UI, skill inspector and idempotent Tracecat sync.
4. Add approval/executor, session revocation and verification/recovery.
5. Load, authorization, failure and restore tests; installation and demo runbook.

Planning estimate: one developer, 7–10 weeks for the complete MVP, subject to integration validation. Proposed benchmark (not measured): 1 million events, 50 EPS sustained, 200 EPS bursts, simple query P95 <2s and bounded two-hop graph P95 <3s. Full stack resource budget: 8 vCPU / 32GB RAM / 200GB SSD; current DB preparation uses less.
