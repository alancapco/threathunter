# Open-source reuse and product research baseline

Consolidated from the earlier conversation; source descriptions require a pinned-release check before deployment. No independent product efficacy test or price comparison has been performed.

## Reuse shortlist
- Tracecat: chosen workflow/case/agent platform. AGPL core with separately licensed enterprise features. Verify actual skill import and case APIs. https://github.com/TracecatHQ/tracecat
- PostgreSQL: chosen analytical store. Native partitions, recursive queries and indexed search first. https://www.postgresql.org/docs/17/
- Wazuh: optional future endpoint telemetry/detection, not required for first synthetic/application-log demo. Full stack adds its own infrastructure. https://documentation.wazuh.com/
- DFIR-IRIS: case-management alternative, not deployed alongside a competing Tracecat case master. https://github.com/dfir-iris/iris-web
- Shuffle: SOAR alternative, not an additional mandatory orchestrator. https://github.com/Shuffle/Shuffle
- Velociraptor: possible later scoped read-only endpoint collection. https://docs.velociraptor.app/
- OpenSearch Security Analytics and Security Onion: alternatives for broader security data/network analytics, excluded from MVP dependency count. Verify each component's license before reuse.

## Comparable products and design lessons
- Microsoft Sentinel / Security Copilot: investigation summaries, query assistance and existing security context. https://learn.microsoft.com/azure/sentinel/sentinel-security-copilot
- Google Security Operations / Gemini and Splunk security/AI tooling: broader SIEM/SOAR comparison candidates; detailed edition/feature verification remains pending.
- Dropzone AI: AI investigation/hunting layer over existing tools, rather than replacement SIEM. https://www.dropzone.ai/
- Prophet Security: investigation, hunting, detection engineering and scoped response; these are vendor descriptions, not validated outcomes. https://www.prophetsecurity.ai/
- Torq / Tines: automation/workflow comparison candidates, not selected dependencies.

Our differentiator is a self-hostable small SOC lab with transparent SKILL.md usage, evidence-linked visualization, bounded deterministic correlation and approved sandbox response, not a claim to outperform established commercial SOCs.

## Skill sources to review
https://github.com/mukul975/Anthropic-Cybersecurity-Skills
https://github.com/trailofbits/skills
https://github.com/openai/plugins
https://github.com/openai/skills (legacy distribution; check deprecation notice)
https://github.com/anthropics/claude-plugins-official/tree/main/plugins/security-guidance

Do not adopt star counts as quality evidence. Check exact licenses, dependencies, defensive scope and runtime permissions per selected file. No whole-pack automatic execution.
