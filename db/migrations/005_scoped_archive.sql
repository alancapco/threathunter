BEGIN;
CREATE TABLE IF NOT EXISTS soc.reset_confirmations(confirmation_id uuid PRIMARY KEY,run_id uuid NOT NULL REFERENCES soc.scenario_runs,caller text NOT NULL,scope_fingerprint text NOT NULL,expires_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS soc.login_attempts(attempt_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,client_ref text NOT NULL,attempted_at timestamptz NOT NULL DEFAULT now(),succeeded boolean NOT NULL);
CREATE INDEX IF NOT EXISTS login_attempts_time_idx ON soc.login_attempts(client_ref,attempted_at);
DO $$ BEGIN
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_api') THEN
 GRANT SELECT,INSERT ON soc.reset_confirmations,soc.login_attempts TO th_api;
 GRANT USAGE,SELECT ON SEQUENCE soc.login_attempts_attempt_id_seq TO th_api;
END IF;
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_worker') THEN GRANT UPDATE ON soc.scenario_runs TO th_worker; END IF;
END $$;
INSERT INTO soc.schema_migrations(version) VALUES ('005_scoped_archive') ON CONFLICT DO NOTHING;
COMMIT;
