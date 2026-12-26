# Local environment — verified 2026-12-20

## PostgreSQL
Container: threathunter-postgres-1, PostgreSQL 17.12, healthy.
Host endpoint: 127.0.0.1:55432; database soc; bootstrap administrator soc_admin.
Password is generated locally in .env (mode 0600); do not commit or pass it into sandboxes. Runtime least-privilege accounts are not implemented yet.
Extensions verified: pg_trgm, pg_stat_statements. Seven SOC tables created including the default event partition. Transactional insert/select/rollback smoke test passed and left no smoke event.

Commands:
```sh
docker compose --project-directory /Users/alanyoung/Orico/code/capco/threathunter up -d --wait postgres
docker compose --project-directory /Users/alanyoung/Orico/code/capco/threathunter ps
docker compose --project-directory /Users/alanyoung/Orico/code/capco/threathunter stop postgres
```
Named volume threathunter_soc_pgdata persists data. Do not use down -v unless intentionally destroying all lab database data after backup and confirmation. Init SQL only runs on a new empty volume; future changes need migrations. Image currently follows postgres:17; pin a tested digest for release.

## Docker Sandboxes
Standalone sbx v0.54.0 is available; legacy docker sandbox is removed. Created running sandbox threathunter-lab, shell kit, 2 CPU/2 GiB, ARM64. No configured host mounts, no workspace mount, no injected secrets, no published ports, shared skills off, static MCP servers none. The agent user has sudo and internal docker group membership: do not describe it as an unprivileged process sandbox or expose host Docker sockets.

Sandbox-specific deny-all rule configured with --deny-network '**'. Existing global policy has 195 allowed hosts; this preparation did not change global rules. HTTPS request to example.com returned proxy HTTP 403. This is one verified denial, not exhaustive egress or host-isolation certification. Broader isolation testing and approved artifact transfer are pending. Database integration is intentionally absent; use scoped gateway access later rather than copying DB administrator credentials.

Commands:
```sh
sbx inspect threathunter-lab
sbx policy ls threathunter-lab
sbx exec threathunter-lab id
sbx stop threathunter-lab
```
No unreviewed third-party skill scripts, malicious code or live-target scans were executed. Tracecat, application backend, investigation UI, detection worker and replay generator remain to be implemented/deployed.
