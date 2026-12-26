from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = (ROOT / 'db/migrations/009_action_identities_requests.sql').read_text()
PROVISION = (ROOT / 'backend/provision.py').read_text()


def test_p2_functions_have_no_caller_supplied_actor_uuid():
    assert 'p_requester uuid' not in MIGRATION
    assert 'p_approver uuid' not in MIGRATION
    assert 'CREATE OR REPLACE FUNCTION soc.action_submit(\n p_action_type text' in MIGRATION
    assert 'CREATE OR REPLACE FUNCTION soc.action_decide(p_request uuid,p_approve boolean,p_reason text,p_expected_revision text)' in MIGRATION


def test_p2_function_acl_matches_exact_signatures_and_default_denies():
    assert 'ALTER FUNCTION soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text) OWNER TO th_action_fn;' in MIGRATION
    assert 'ALTER FUNCTION soc.action_decide(uuid,boolean,text,text) OWNER TO th_action_fn;' in MIGRATION
    assert 'REVOKE ALL ON FUNCTION soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text) FROM PUBLIC;' in MIGRATION
    assert 'REVOKE ALL ON FUNCTION soc.action_decide(uuid,boolean,text,text) FROM PUBLIC;' in MIGRATION
    assert 'GRANT EXECUTE ON FUNCTION soc.action_submit' not in MIGRATION
    assert 'GRANT EXECUTE ON FUNCTION soc.action_decide' not in MIGRATION


def test_p2_identity_and_request_tables_are_default_denied():
    assert 'REVOKE ALL ON soc.action_identities,soc.action_sessions,soc.action_requests,soc.action_request_audit FROM PUBLIC,th_api,th_worker,th_query,th_auth;' in MIGRATION
    assert 'GRANT SELECT (identity_id,username,role,source_scope,enabled,password_hash) ON soc.action_identities TO th_authn;' in MIGRATION
    assert 'GRANT SELECT (identity_id,username,role,source_scope,enabled,password_hash) ON soc.action_identities TO th_auth;' not in MIGRATION


def test_provision_uses_explicit_sequences_and_no_wide_grants():
    assert 'ON ALL TABLES IN SCHEMA soc' not in PROVISION
    assert 'ON ALL SEQUENCES IN SCHEMA soc' not in PROVISION
    assert 'CREATE ROLE th_auth LOGIN' in PROVISION
    assert PROVISION.index('CREATE ROLE th_auth LOGIN') < PROVISION.index("for migration in sorted")
    assert 'soc.action_sessions' in PROVISION
