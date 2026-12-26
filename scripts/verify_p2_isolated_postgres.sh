#!/usr/bin/env bash
# Disposable P2 database verification. It never reads .env or connects to runtime services.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAMP="p2verify-$$"
CONTAINER="th-p2-verify-${STAMP}"
NETWORK="th-p2-verify-net-${STAMP}"
VOLUME="th-p2-verify-vol-${STAMP}"
IMAGE="postgres:16-alpine"

cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

psql_super() { docker exec -i "$CONTAINER" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres "$@"; }
psql_role() { local role="$1"; shift; docker exec -i "$CONTAINER" psql -X -v ON_ERROR_STOP=1 -U "$role" -d postgres "$@"; }
expect_failure() {
  local label="$1"; shift
  if "$@" >/tmp/"${STAMP}-${label}.out" 2>&1; then
    cat /tmp/"${STAMP}-${label}.out" >&2
    echo "expected failure succeeded: ${label}" >&2
    exit 1
  fi
  printf 'PASS %s\n' "$label"
}

printf 'Starting isolated PostgreSQL: container=%s network=%s volume=%s\n' "$CONTAINER" "$NETWORK" "$VOLUME"
docker network create --internal "$NETWORK" >/dev/null
docker volume create "$VOLUME" >/dev/null
docker run -d --rm --platform linux/amd64 --name "$CONTAINER" --network "$NETWORK" \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$VOLUME:/var/lib/postgresql/data" \
  -v "$ROOT:/repo:ro" \
  "$IMAGE" >/dev/null
# Do not trust one pg_isready response during postmaster startup: require three
# consecutive probes, then separately retry the first real SQL connection.
stable_probes=0
for _ in $(seq 1 45); do
  if docker exec "$CONTAINER" pg_isready -U postgres -d postgres >/dev/null 2>&1; then
    stable_probes=$((stable_probes + 1))
    if [[ "$stable_probes" -ge 3 ]]; then
      break
    fi
  else
    stable_probes=0
  fi
  sleep 1
done
if [[ "$stable_probes" -lt 3 ]]; then
  echo 'PostgreSQL did not reach stable readiness within 45 seconds' >&2
  docker logs "$CONTAINER" >&2 || true
  exit 1
fi
first_sql_ready=false
for _ in $(seq 1 10); do
  if docker exec "$CONTAINER" psql -X -qAt -v ON_ERROR_STOP=1 -U postgres -d postgres -c 'SELECT 1' >/dev/null 2>&1; then
    first_sql_ready=true
    break
  fi
  sleep 1
done
if [[ "$first_sql_ready" != true ]]; then
  echo 'PostgreSQL rejected the first SQL connection after stable readiness' >&2
  docker logs "$CONTAINER" >&2 || true
  exit 1
fi

# Provision only disposable roles; never obtain runtime credentials.
psql_super -c "CREATE ROLE th_auth LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
psql_super -c "CREATE ROLE th_action_fn NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
psql_super -c "CREATE ROLE th_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
psql_super -c "CREATE ROLE th_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
psql_super -c "CREATE ROLE th_query LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"
psql_super -c "CREATE ROLE th_p2_verifier LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;"

# Full dependency chain is applied from the read-only repository mount.
for migration in \
  db/init/001_bootstrap.sql \
  db/migrations/002_foundation.sql \
  db/migrations/003_tracecat_fences.sql \
  db/migrations/004_worker_manifest_grant.sql \
  db/migrations/005_scoped_archive.sql \
  db/migrations/006_query_role_minimization.sql \
  db/migrations/007_tracecat_bridge_runtime_grants.sql \
  db/migrations/008_g5_case_sync.sql \
  db/migrations/009_action_identities_requests.sql \
  db/migrations/010_action_session_api.sql; do
  psql_super -f "/repo/$migration" >/dev/null
  printf 'PASS migration %s\n' "$migration"
done
psql_super -Atc "SELECT count(*) FROM soc.schema_migrations WHERE version IN ('005_scoped_archive','009_action_identities_requests','010_action_session_api');" | grep -qx 3
printf 'PASS migration ledger 005/009/010\n'

# The verifier role represents only the trusted backend transaction boundary in this disposable DB.
psql_super -c "GRANT USAGE ON SCHEMA soc TO th_p2_verifier; GRANT EXECUTE ON FUNCTION soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text),soc.action_decide(uuid,boolean,text,text) TO th_p2_verifier;" >/dev/null

# ACL denial: th_api has neither direct P2 table access nor function EXECUTE.
expect_failure api_select_p2 psql_role th_api -c "SELECT * FROM soc.action_requests;"
expect_failure api_insert_p2 psql_role th_api -c "INSERT INTO soc.action_requests(requester_id,action_type,target,evidence,expected_revision,canonical_hash,expires_at,idempotency_key) VALUES(gen_random_uuid(),'sandbox.session.revoke','{}','{}','r','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',now()+interval '1 minute','x');"
expect_failure api_submit_execute psql_role th_api -c "SELECT soc.action_submit('sandbox.session.revoke','{}','{}','r','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',now()+interval '1 minute','x');"
expect_failure api_decide_execute psql_role th_api -c "SELECT soc.action_decide(gen_random_uuid(),true,'x','r');"

# th_auth can use only the reviewed lookup function, not directly select identity hashes.
psql_super -c "INSERT INTO soc.action_identities(identity_id,username,role,source_scope,password_hash) VALUES ('00000000-0000-0000-0000-000000000001','requester','requester','[\"sandbox-app\"]','scrypt\$test'),('00000000-0000-0000-0000-000000000002','approver_one','approver','[\"sandbox-app\"]','scrypt\$test'),('00000000-0000-0000-0000-000000000003','approver_two','approver','[\"sandbox-app\"]','scrypt\$test');" >/dev/null
psql_role th_auth -Atc "SELECT username FROM soc.action_auth_lookup('requester');" | grep -qx requester
expect_failure auth_direct_hash psql_role th_auth -c "SELECT password_hash FROM soc.action_identities;"
printf 'PASS auth lookup is function-only\n'

# th_action_api is function-only: direct P2 access remains denied, while the
# 010 session boundary can create and resolve only a hashed action session.
expect_failure action_api_select_p2 psql_role th_action_api -c "SELECT * FROM soc.action_requests;"
expect_failure action_api_insert_session psql_role th_action_api -c "INSERT INTO soc.sessions(session_hash,caller,role,sources,csrf_hash,expires_at) VALUES(repeat('d',64),'x','requester','[]',repeat('e',64),now()+interval '1 minute');"
psql_role th_action_api -c "SELECT soc.action_session_create('00000000-0000-0000-0000-000000000001',repeat('d',64),repeat('e',64),now()+interval '5 minutes');" >/dev/null
psql_role th_action_api -Atc "SELECT role FROM soc.action_session_current(repeat('d',64));" | grep -qx requester
ACTION_API_REQUEST_ID="$(psql_role th_action_api -qAtc "WITH ctx AS (SELECT set_config('soc.action_session_hash',repeat('d',64),true)) SELECT soc.action_submit('sandbox.session.revoke','{\"source\":\"sandbox-app\"}','{}','action-api-r1','dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd',now()+interval '5 minutes','action-api-projection') FROM ctx;")"
[[ "$ACTION_API_REQUEST_ID" =~ ^[0-9a-f-]{36}$ ]]
psql_role th_action_api -Atc "WITH ctx AS (SELECT set_config('soc.action_session_hash',repeat('d',64),true)) SELECT p.status FROM ctx CROSS JOIN LATERAL soc.action_request_projection('$ACTION_API_REQUEST_ID') p;" | grep -qx pending_approval
psql_role th_action_api -c "SELECT soc.action_session_revoke(repeat('d',64));" >/dev/null
psql_role th_action_api -Atc "SELECT count(*) FROM soc.action_session_current(repeat('d',64));" | grep -qx 0
printf 'PASS action API is function-only with hashed session lifecycle and scoped projection\n'

# Create server-side sessions and their identity bindings using superuser setup, then call only through verifier.
psql_super -c "INSERT INTO soc.sessions(session_hash,caller,role,sources,csrf_hash,expires_at) VALUES (repeat('a',64),'p2','requester','[\"sandbox-app\"]','x',now()+interval '1 hour'),(repeat('b',64),'p2','approver','[\"sandbox-app\"]','x',now()+interval '1 hour'),(repeat('c',64),'p2','approver','[\"sandbox-app\"]','x',now()+interval '1 hour'); INSERT INTO soc.action_sessions(session_hash,identity_id,role,source_scope) VALUES (repeat('a',64),'00000000-0000-0000-0000-000000000001','requester','[\"sandbox-app\"]'),(repeat('b',64),'00000000-0000-0000-0000-000000000002','approver','[\"sandbox-app\"]'),(repeat('c',64),'00000000-0000-0000-0000-000000000003','approver','[\"sandbox-app\"]');" >/dev/null

# Self approval is rejected at the database boundary even for a manually seeded malformed workflow candidate.
SELF_ID="11111111-1111-1111-1111-111111111111"
psql_super -c "INSERT INTO soc.action_requests(request_id,requester_id,action_type,target,evidence,expected_revision,canonical_hash,expires_at,idempotency_key) VALUES ('$SELF_ID','00000000-0000-0000-0000-000000000002','sandbox.session.revoke','{\"source\":\"sandbox-app\"}','{}','self-r','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',now()+interval '5 minutes','self');" >/dev/null
expect_failure self_approval psql_role th_p2_verifier -c "BEGIN; SELECT set_config('soc.action_session_hash',repeat('b',64),true); SELECT soc.action_decide('$SELF_ID',true,'self','self-r'); COMMIT;"
psql_super -Atc "SELECT status || ':' || (SELECT count(*) FROM soc.action_request_audit WHERE request_id='$SELF_ID') FROM soc.action_requests WHERE request_id='$SELF_ID';" | grep -qx 'pending_approval:0'
printf 'PASS self approval rollback\n'

# Valid request, then two separate database clients race to decide it.
REQUEST_ID="$(psql_role th_p2_verifier -qAtc "WITH ctx AS (SELECT set_config('soc.action_session_hash',repeat('a',64),true)) SELECT soc.action_submit('sandbox.session.revoke','{\"source\":\"sandbox-app\",\"session_id\":\"s1\"}','{}','r1','bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',now()+interval '5 minutes','race') FROM ctx;")"
[[ "$REQUEST_ID" =~ ^[0-9a-f-]{36}$ ]]
run_decision() {
  local hash="$1" reason="$2" out="$3"
  docker exec "$CONTAINER" psql -X -v ON_ERROR_STOP=1 -U th_p2_verifier -d postgres -c "BEGIN; SELECT set_config('soc.action_session_hash',repeat('$hash',64),true); SELECT soc.action_decide('$REQUEST_ID',true,'$reason','r1'); COMMIT;" >"$out" 2>&1
}
run_decision b first "/tmp/${STAMP}-one.out" & one_pid=$!
run_decision c second "/tmp/${STAMP}-two.out" & two_pid=$!
wait "$one_pid" || one_failed=1
wait "$two_pid" || two_failed=1
successes=0
[[ ${one_failed:-0} -eq 0 ]] && successes=$((successes + 1))
[[ ${two_failed:-0} -eq 0 ]] && successes=$((successes + 1))
[[ "$successes" -eq 1 ]]
psql_super -Atc "SELECT status || ':' || (SELECT count(*) FROM soc.action_request_audit WHERE request_id='$REQUEST_ID' AND event_name IN ('approved','rejected')) FROM soc.action_requests WHERE request_id='$REQUEST_ID';" | grep -Eq '^(approved|rejected):1$'
printf 'PASS concurrent decisions one terminal state and one decision audit\n'

# Failed submit must roll back before either request or audit write.
expect_failure failed_submit_atomic psql_role th_p2_verifier -c "BEGIN; SELECT set_config('soc.action_session_hash',repeat('a',64),true); SELECT soc.action_submit('sandbox.session.revoke','{\"source\":\"forbidden\"}','{}','r2','cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc',now()+interval '5 minutes','atomic-fail'); COMMIT;"
psql_super -Atc "SELECT count(*) FROM soc.action_requests WHERE idempotency_key='atomic-fail'; SELECT count(*) FROM soc.action_request_audit a JOIN soc.action_requests r ON r.request_id=a.request_id WHERE r.idempotency_key='atomic-fail';" | tr '\n' ' ' | grep -qx '0 0 '
printf 'PASS failed transaction has no orphan request or audit\n'
printf 'PASS isolated P2 verification complete; cleanup is automatic\n'
