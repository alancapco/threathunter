BEGIN;
-- P2 session boundary: credentials are provisioned out-of-band, never in a migration.
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='th_action_api') THEN
   CREATE ROLE th_action_api LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='th_action_session_fn') THEN
   CREATE ROLE th_action_session_fn NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
END $$;

CREATE OR REPLACE FUNCTION soc.action_session_create(
 p_identity_id uuid,p_session_hash text,p_csrf_hash text,p_expires_at timestamptz)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_role text; v_scope jsonb;
BEGIN
 IF length(p_session_hash)<>64 OR length(p_csrf_hash)<>64 OR p_expires_at<=now() OR p_expires_at>now()+interval '30 minutes' THEN
   RAISE EXCEPTION 'invalid action session' USING ERRCODE='22023';
 END IF;
 SELECT role,source_scope INTO v_role,v_scope FROM soc.action_identities WHERE identity_id=p_identity_id AND enabled;
 IF NOT FOUND THEN RAISE EXCEPTION 'action identity invalid' USING ERRCODE='42501'; END IF;
 INSERT INTO soc.sessions(session_hash,caller,role,sources,csrf_hash,expires_at)
 VALUES(p_session_hash,'action:'||p_identity_id,v_role,v_scope,p_csrf_hash,p_expires_at);
 INSERT INTO soc.action_sessions(session_hash,identity_id,role,source_scope)
 VALUES(p_session_hash,p_identity_id,v_role,v_scope);
END $$;

CREATE OR REPLACE FUNCTION soc.action_session_revoke(p_session_hash text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF length(p_session_hash)<>64 THEN RAISE EXCEPTION 'invalid action session' USING ERRCODE='22023'; END IF;
 DELETE FROM soc.sessions WHERE session_hash=p_session_hash;
END $$;

CREATE OR REPLACE FUNCTION soc.action_session_current(p_session_hash text)
RETURNS TABLE(identity_id uuid,role text,source_scope jsonb,csrf_hash text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF length(p_session_hash)<>64 THEN RAISE EXCEPTION 'invalid action session' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT i.identity_id,s.role,s.source_scope,ss.csrf_hash
 FROM soc.action_sessions s JOIN soc.action_identities i ON i.identity_id=s.identity_id
 JOIN soc.sessions ss ON ss.session_hash=s.session_hash
 WHERE s.session_hash=p_session_hash AND i.enabled AND ss.expires_at>now();
END $$;

CREATE OR REPLACE FUNCTION soc.action_request_projection(p_request uuid)
RETURNS TABLE(request_id uuid,requester_id uuid,approver_id uuid,action_type text,target jsonb,evidence jsonb,expected_revision text,status text,expires_at timestamptz,created_at timestamptz,decided_at timestamptz,execution_state text,execution_receipt jsonb,executed_at timestamptz,verified_at timestamptz,recovered_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_actor record;
BEGIN
 SELECT * INTO v_actor FROM soc.action_session_identity();
 RETURN QUERY SELECT r.request_id,r.requester_id,r.approver_id,r.action_type,r.target,r.evidence,r.expected_revision,r.status,r.expires_at,r.created_at,r.decided_at,r.execution_state,r.execution_receipt,r.executed_at,r.verified_at,r.recovered_at
 FROM soc.action_requests r
 WHERE r.request_id=p_request
   AND r.target->>'source' IS NOT NULL
   AND v_actor.source_scope @> jsonb_build_array(r.target->>'source')
   AND (v_actor.role='approver' OR r.requester_id=v_actor.identity_id);
END $$;

ALTER FUNCTION soc.action_session_create(uuid,text,text,timestamptz) OWNER TO th_action_session_fn;
ALTER FUNCTION soc.action_session_revoke(text) OWNER TO th_action_session_fn;
ALTER FUNCTION soc.action_session_current(text) OWNER TO th_action_session_fn;
ALTER FUNCTION soc.action_request_projection(uuid) OWNER TO th_action_session_fn;
REVOKE ALL ON FUNCTION soc.action_session_create(uuid,text,text,timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_session_revoke(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_session_current(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_request_projection(uuid) FROM PUBLIC;
GRANT USAGE ON SCHEMA soc TO th_action_api,th_action_session_fn;
GRANT SELECT ON soc.action_identities,soc.action_sessions,soc.sessions,soc.action_requests TO th_action_session_fn;
GRANT SELECT (execution_state,execution_receipt) ON soc.action_requests TO th_action_api;
GRANT UPDATE (execution_state,execution_receipt,executed_at,verified_at,recovered_at) ON soc.action_requests TO th_action_api;
GRANT INSERT ON soc.action_request_audit TO th_action_api;
GRANT INSERT,DELETE ON soc.sessions,soc.action_sessions TO th_action_session_fn;
GRANT EXECUTE ON FUNCTION soc.action_session_identity() TO th_action_session_fn;
GRANT EXECUTE ON FUNCTION soc.action_session_create(uuid,text,text,timestamptz),soc.action_session_revoke(text),soc.action_session_current(text),soc.action_request_projection(uuid),soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text),soc.action_decide(uuid,boolean,text,text) TO th_action_api;
REVOKE ALL ON soc.action_identities,soc.action_sessions,soc.action_requests,soc.action_request_audit,soc.sessions FROM th_action_api;
INSERT INTO soc.schema_migrations(version) VALUES ('010_action_session_api') ON CONFLICT DO NOTHING;
COMMIT;
