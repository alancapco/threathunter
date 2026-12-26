#!/usr/bin/env bash
# Disposable G5 case-sync PostgreSQL verification.
# Never reads .env or connects to runtime services; all resources are PID-stamped and removed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAMP="caseverify-$$"
DB_CONTAINER="th-caseverify-db-${STAMP}"
TEST_CONTAINER="th-caseverify-test-${STAMP}"
NETWORK="th-caseverify-net-${STAMP}"
VOLUME="th-caseverify-vol-${STAMP}"
DEPS_VOLUME="th-caseverify-deps-${STAMP}"
BUILDER_CONTAINER="th-caseverify-build-${STAMP}"
DB_NAME="th_test_case_sync_$$"
DB_USER="th_case_test_$$"
DB_HOST="$DB_CONTAINER"
DB_PASSWORD="case-verify-$$"

cleanup() {
  docker rm -f "$TEST_CONTAINER" "$DB_CONTAINER" "$BUILDER_CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" "$DEPS_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

printf 'Starting isolated PostgreSQL: db=%s test=%s network=%s volume=%s\n' \
  "$DB_CONTAINER" "$TEST_CONTAINER" "$NETWORK" "$VOLUME"
docker network create --internal "$NETWORK" >/dev/null
docker volume create "$VOLUME" >/dev/null
docker volume create "$DEPS_VOLUME" >/dev/null

# The internal test network has no DNS. Install dependencies into a disposable
# volume from a short-lived default-bridge builder, then mount that volume read-only.
printf 'Installing test dependencies into disposable volume\n'
docker run --rm --platform linux/amd64 --name "$BUILDER_CONTAINER" \
  -v "$ROOT:/repo:ro" -v "$DEPS_VOLUME:/deps" \
  -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
  python:3.11-slim pip install -q -t /deps -r /repo/backend/requirements.txt >/dev/null

docker run -d --rm --platform linux/amd64 --name "$DB_CONTAINER" --network "$NETWORK" \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$VOLUME:/var/lib/postgresql/data" \
  -v "$ROOT:/repo:ro" \
  postgres:16-alpine >/dev/null

# Do not trust a single pg_isready during postmaster startup: require three
# consecutive probes, then separately retry the first real SQL connection.
stable_probes=0
for _ in $(seq 1 45); do
  if docker exec "$DB_CONTAINER" pg_isready -U postgres -d postgres >/dev/null 2>&1; then
    stable_probes=$((stable_probes + 1))
    [[ "$stable_probes" -ge 3 ]] && break
  else
    stable_probes=0
  fi
  sleep 1
done
if [[ "$stable_probes" -lt 3 ]]; then
  echo 'PostgreSQL did not reach stable readiness within 45 seconds' >&2
  docker logs "$DB_CONTAINER" >&2 || true
  exit 1
fi
first_sql_ready=false
for _ in $(seq 1 10); do
  if docker exec "$DB_CONTAINER" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres -d postgres -c 'SELECT 1' >/dev/null 2>&1; then
    first_sql_ready=true
    break
  fi
  sleep 1
done
if [[ "$first_sql_ready" != true ]]; then
  echo 'PostgreSQL rejected the first SQL connection after stable readiness' >&2
  docker logs "$DB_CONTAINER" >&2 || true
  exit 1
fi

psql_super() { docker exec -i "$DB_CONTAINER" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres -d postgres "$@"; }
psql_super -c "CREATE DATABASE ${DB_NAME};" >/dev/null
psql_super -c "CREATE ROLE ${DB_USER} LOGIN PASSWORD '${DB_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;" >/dev/null
psql_super -c "CREATE ROLE th_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; CREATE ROLE th_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; CREATE ROLE th_query LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;" >/dev/null

for migration in \
  db/init/001_bootstrap.sql \
  db/migrations/002_foundation.sql \
  db/migrations/003_tracecat_fences.sql \
  db/migrations/004_worker_manifest_grant.sql \
  db/migrations/005_scoped_archive.sql \
  db/migrations/006_query_role_minimization.sql \
  db/migrations/007_tracecat_bridge_runtime_grants.sql \
  db/migrations/008_g5_case_sync.sql; do
  docker exec -i "$DB_CONTAINER" psql -X -q -v ON_ERROR_STOP=1 -U postgres -d "$DB_NAME" -f "/repo/$migration" >/dev/null
  printf 'PASS migration %s\n' "$migration"
done

# The disposable test user needs explicit schema/table access; migrations revoke PUBLIC.
docker exec -i "$DB_CONTAINER" psql -X -q -v ON_ERROR_STOP=1 -U postgres -d "$DB_NAME" -c \
  "GRANT USAGE ON SCHEMA soc TO ${DB_USER}; GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA soc TO ${DB_USER}; GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA soc TO ${DB_USER};" >/dev/null
printf 'PASS isolated test user grants\n'

TEST_DB_URL="postgresql://${DB_USER}:${DB_PASSWORD}@${DB_HOST}:5432/${DB_NAME}"
CREDS_JSON='{"case-verify-token":{"caller":"case-verify","role":"operator","sources":["replay:*"]}}'
OPERATOR_JSON='{"username":"case-verify-operator","password":"case-verify-password","sources":["replay:*"]}'
BRIDGE_TOKEN="case-verify-bridge-token-at-least-32-characters"

printf 'Starting isolated test container and running PostgreSQL case-sync tests\n'
docker run -d --rm --platform linux/amd64 --name "$TEST_CONTAINER" --network "$NETWORK" \
  -v "$ROOT:/repo:ro" -v "$DEPS_VOLUME:/deps:ro" \
  -e PYTHONPATH=/deps \
  python:3.11-slim sleep infinity >/dev/null

set +e
docker exec -i \
  -e TH_REQUIRE_POSTGRES_TESTS=1 \
  -e "TH_TEST_DATABASE_URL=$TEST_DB_URL" \
  -e "TH_TEST_DATABASE_HOST=$DB_HOST" \
  -e "TH_TEST_DATABASE_NAME=$DB_NAME" \
  -e "TH_TEST_DATABASE_USER=$DB_USER" \
  -e "TH_TEST_CREDENTIALS_JSON=$CREDS_JSON" \
  -e "TH_TEST_OPERATOR_JSON=$OPERATOR_JSON" \
  -e "TH_TEST_BRIDGE_TOKEN=$BRIDGE_TOKEN" \
  "$TEST_CONTAINER" python -m pytest -q \
    /repo/backend/tests/test_g5_case_sync.py \
    /repo/backend/tests/test_tracecat_repository_postgres.py \
    /repo/backend/tests/test_tracecat_bridge_http.py
PYTEST_STATUS=$?
set -e

if [[ "$PYTEST_STATUS" -eq 0 ]]; then
  printf 'PASS isolated case-sync PostgreSQL verification; cleanup is automatic\n'
fi
exit "$PYTEST_STATUS"
