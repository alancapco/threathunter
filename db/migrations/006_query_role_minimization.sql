BEGIN;
DO $$ BEGIN
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_query') THEN
 REVOKE SELECT ON ALL TABLES IN SCHEMA soc FROM th_query;
 GRANT SELECT ON soc.events,soc.entities,soc.relations,soc.relation_evidence,soc.alerts,soc.alert_evidence,soc.scenario_runs TO th_query;
END IF;
END $$;
INSERT INTO soc.schema_migrations(version) VALUES ('006_query_role_minimization') ON CONFLICT DO NOTHING;
COMMIT;
