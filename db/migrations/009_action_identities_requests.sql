BEGIN;
-- Provision the restricted authentication role in the local lab. Credentials are
-- injected out-of-band; this role has no direct table access.
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='th_auth') THEN
   CREATE ROLE th_auth LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_action_fn') THEN CREATE ROLE th_action_fn NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_authn') THEN CREATE ROLE th_authn NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; END IF;
END $$;
-- Roles are provisioned above so the migration is self-contained.
CREATE TABLE soc.action_identities (
 identity_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 username text NOT NULL UNIQUE CHECK (length(username) BETWEEN 1 AND 100),
 role text NOT NULL CHECK (role IN ('requester','approver')),
 source_scope jsonb NOT NULL CHECK (jsonb_typeof(source_scope)='array'),
 enabled boolean NOT NULL DEFAULT true,
 password_hash text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE soc.action_requests (
 request_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 requester_id uuid NOT NULL REFERENCES soc.action_identities(identity_id),
 approver_id uuid REFERENCES soc.action_identities(identity_id),
 action_type text NOT NULL CHECK (action_type='sandbox.session.revoke'),
 target jsonb NOT NULL CHECK (jsonb_typeof(target)='object'),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object'),
 expected_revision text NOT NULL,
 canonical_hash text NOT NULL CHECK (canonical_hash ~ '^[0-9a-f]{64}$'),
 status text NOT NULL DEFAULT 'pending_approval' CHECK (status IN ('pending_approval','approved','rejected','expired')),
 expires_at timestamptz NOT NULL CHECK (expires_at > created_at),
 idempotency_key text NOT NULL,
 decision_reason text,
 decided_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 execution_state text NOT NULL DEFAULT 'not_started' CHECK (execution_state IN ('not_started','running','executed','verified','recovered','unknown')),
 execution_receipt jsonb,
 executed_at timestamptz,
 verified_at timestamptz,
 recovered_at timestamptz,
 CONSTRAINT action_request_execution_receipt_object CHECK (execution_receipt IS NULL OR jsonb_typeof(execution_receipt)='object'),
 CONSTRAINT action_request_not_self_approved CHECK (approver_id IS NULL OR approver_id <> requester_id),
 CONSTRAINT action_request_decision_consistency CHECK (
   (status='pending_approval' AND approver_id IS NULL AND decided_at IS NULL AND decision_reason IS NULL)
   OR (status IN ('approved','rejected') AND approver_id IS NOT NULL AND decided_at IS NOT NULL AND length(decision_reason)>0)
   OR (status='expired' AND approver_id IS NULL AND decided_at IS NOT NULL AND decision_reason IS NULL)),
 UNIQUE(requester_id,idempotency_key)
);
CREATE INDEX action_requests_requester_idx ON soc.action_requests(requester_id,created_at DESC);
CREATE INDEX action_requests_approver_idx ON soc.action_requests(approver_id,created_at DESC);
CREATE TABLE soc.action_sessions(
 session_hash text PRIMARY KEY REFERENCES soc.sessions(session_hash) ON DELETE CASCADE,
 identity_id uuid NOT NULL REFERENCES soc.action_identities(identity_id),
 role text NOT NULL CHECK (role IN ('requester','approver')),
 source_scope jsonb NOT NULL CHECK (jsonb_typeof(source_scope)='array'),
 issued_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX action_sessions_identity_idx ON soc.action_sessions(identity_id);
CREATE OR REPLACE FUNCTION soc.action_session_consistency()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_role text; v_scope jsonb;
BEGIN
 SELECT role,source_scope INTO v_role,v_scope FROM soc.action_identities WHERE identity_id=NEW.identity_id;
 IF NOT FOUND OR NEW.role<>v_role OR NEW.source_scope<>v_scope THEN RAISE EXCEPTION 'action session does not match identity' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER action_session_consistency BEFORE INSERT OR UPDATE ON soc.action_sessions FOR EACH ROW EXECUTE FUNCTION soc.action_session_consistency();
CREATE OR REPLACE FUNCTION soc.action_request_immutable()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF OLD.requester_id<>NEW.requester_id OR OLD.action_type<>NEW.action_type OR OLD.target<>NEW.target OR OLD.evidence<>NEW.evidence OR OLD.expected_revision<>NEW.expected_revision OR OLD.canonical_hash<>NEW.canonical_hash OR OLD.idempotency_key<>NEW.idempotency_key OR OLD.expires_at<>NEW.expires_at OR (OLD.status IN ('approved','rejected','expired') AND (NEW.status<>OLD.status OR NEW.approver_id IS DISTINCT FROM OLD.approver_id OR NEW.decision_reason IS DISTINCT FROM OLD.decision_reason OR NEW.decided_at IS DISTINCT FROM OLD.decided_at)) THEN RAISE EXCEPTION 'immutable action request' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER action_request_immutable BEFORE UPDATE ON soc.action_requests FOR EACH ROW EXECUTE FUNCTION soc.action_request_immutable();
CREATE TABLE soc.action_request_audit (
 audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 request_id uuid NOT NULL REFERENCES soc.action_requests(request_id),
 actor_id uuid REFERENCES soc.action_identities(identity_id),
 event_name text NOT NULL CHECK (event_name IN ('requested','approved','rejected','expired')),
 detail jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(detail)='object'),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE OR REPLACE FUNCTION soc.action_session_identity()
RETURNS TABLE(identity_id uuid,role text,source_scope jsonb) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_session_hash text;
BEGIN
 v_session_hash:=current_setting('soc.action_session_hash',true);
 IF v_session_hash IS NULL OR length(v_session_hash)<>64 THEN RAISE EXCEPTION 'action session context missing' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT i.identity_id,s.role,s.source_scope FROM soc.action_sessions s JOIN soc.action_identities i ON i.identity_id=s.identity_id JOIN soc.sessions ss ON ss.session_hash=s.session_hash WHERE s.session_hash=v_session_hash AND i.enabled AND ss.expires_at>now();
 IF NOT FOUND THEN RAISE EXCEPTION 'action session invalid' USING ERRCODE='42501'; END IF;
END $$;
CREATE OR REPLACE FUNCTION soc.action_submit(
 p_action_type text,p_target jsonb,p_evidence jsonb,p_expected_revision text,p_canonical_hash text,p_expires_at timestamptz,p_idempotency_key text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_id uuid; v_actor record;
BEGIN
 SELECT * INTO v_actor FROM soc.action_session_identity();
 IF v_actor.role<>'requester' THEN RAISE EXCEPTION 'action forbidden' USING ERRCODE='42501'; END IF;
 IF jsonb_typeof(p_target)<>'object' OR NOT (v_actor.source_scope @> jsonb_build_array(p_target->>'source')) THEN RAISE EXCEPTION 'action source forbidden' USING ERRCODE='42501'; END IF;
 IF p_action_type<>'sandbox.session.revoke' OR p_expires_at<=now() OR p_expires_at>now()+interval '15 minutes' OR length(p_idempotency_key) NOT BETWEEN 1 AND 200 THEN RAISE EXCEPTION 'invalid action request' USING ERRCODE='22023'; END IF;
 INSERT INTO soc.action_requests(requester_id,action_type,target,evidence,expected_revision,canonical_hash,expires_at,idempotency_key) VALUES(v_actor.identity_id,p_action_type,p_target,p_evidence,p_expected_revision,p_canonical_hash,p_expires_at,p_idempotency_key) ON CONFLICT(requester_id,idempotency_key) DO NOTHING RETURNING request_id INTO v_id;
 IF v_id IS NULL THEN SELECT request_id INTO v_id FROM soc.action_requests WHERE requester_id=v_actor.identity_id AND idempotency_key=p_idempotency_key AND canonical_hash=p_canonical_hash; IF v_id IS NULL THEN RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505'; END IF; RETURN v_id; END IF;
 INSERT INTO soc.action_request_audit(request_id,actor_id,event_name,detail) VALUES(v_id,v_actor.identity_id,'requested','{}'); RETURN v_id;
END $$;
CREATE OR REPLACE FUNCTION soc.action_decide(p_request uuid,p_approve boolean,p_reason text,p_expected_revision text)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE v_actor record; v_row soc.action_requests%ROWTYPE; v_status text;
BEGIN
 SELECT * INTO v_actor FROM soc.action_session_identity();
 IF v_actor.role<>'approver' THEN RAISE EXCEPTION 'action forbidden' USING ERRCODE='42501'; END IF;
 SELECT * INTO v_row FROM soc.action_requests WHERE request_id=p_request FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'action not found' USING ERRCODE='P0002'; END IF;
 IF v_row.requester_id=v_actor.identity_id OR v_row.status<>'pending_approval' OR v_row.expires_at<=now() OR v_row.expected_revision<>p_expected_revision THEN RAISE EXCEPTION 'stale action request' USING ERRCODE='40001'; END IF;
 IF length(p_reason) NOT BETWEEN 1 AND 1000 THEN RAISE EXCEPTION 'reason required' USING ERRCODE='22023'; END IF;
 v_status:=CASE WHEN p_approve THEN 'approved' ELSE 'rejected' END;
 UPDATE soc.action_requests SET status=v_status,approver_id=v_actor.identity_id,decision_reason=p_reason,decided_at=now() WHERE request_id=p_request;
 INSERT INTO soc.action_request_audit(request_id,actor_id,event_name,detail) VALUES(p_request,v_actor.identity_id,v_status,'{}'); RETURN v_status;
END $$;
CREATE OR REPLACE FUNCTION soc.action_auth_lookup(p_username text)
RETURNS TABLE(identity_id uuid,username text,role text,source_scope jsonb,enabled boolean,password_hash text)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,soc
AS $$ SELECT i.identity_id,i.username,i.role,i.source_scope,i.enabled,i.password_hash FROM soc.action_identities i WHERE i.username=p_username $$;
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_authn') THEN CREATE ROLE th_authn NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_action_fn') THEN RAISE EXCEPTION 'Provision th_action_fn NOLOGIN before migration 009'; END IF;
END $$;
ALTER FUNCTION soc.action_session_consistency() OWNER TO th_action_fn;
ALTER FUNCTION soc.action_request_immutable() OWNER TO th_action_fn;
ALTER FUNCTION soc.action_session_identity() OWNER TO th_action_fn;
ALTER FUNCTION soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text) OWNER TO th_action_fn;
ALTER FUNCTION soc.action_decide(uuid,boolean,text,text) OWNER TO th_action_fn;
ALTER FUNCTION soc.action_auth_lookup(text) OWNER TO th_authn;
REVOKE ALL ON FUNCTION soc.action_session_identity() FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_submit(text,jsonb,jsonb,text,text,timestamptz,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_decide(uuid,boolean,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION soc.action_auth_lookup(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION soc.action_auth_lookup(text) TO th_auth;
REVOKE ALL ON soc.action_identities,soc.action_sessions,soc.action_requests,soc.action_request_audit FROM PUBLIC,th_api,th_worker,th_query,th_auth;
REVOKE ALL ON SEQUENCE soc.action_request_audit_audit_id_seq FROM PUBLIC,th_api,th_worker,th_query,th_auth;
GRANT USAGE ON SCHEMA soc TO th_auth,th_authn,th_action_fn;
GRANT SELECT (identity_id,username,role,source_scope,enabled,password_hash) ON soc.action_identities TO th_authn;
GRANT SELECT ON soc.action_identities,soc.action_sessions,soc.sessions,soc.action_requests TO th_action_fn;
GRANT INSERT,UPDATE ON soc.action_requests TO th_action_fn;
GRANT INSERT ON soc.action_request_audit TO th_action_fn;
GRANT USAGE,SELECT ON SEQUENCE soc.action_request_audit_audit_id_seq TO th_action_fn;
INSERT INTO soc.schema_migrations(version) VALUES ('009_action_identities_requests');
COMMIT;
