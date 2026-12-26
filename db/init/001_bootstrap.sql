CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS soc;

CREATE TABLE soc.ingest_keys (
  source text NOT NULL,
  source_event_id text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, source_event_id)
);

CREATE TABLE soc.events (
  event_time timestamptz NOT NULL,
  event_id uuid NOT NULL DEFAULT gen_random_uuid(),
  ingested_at timestamptz NOT NULL DEFAULT now(),
  source text NOT NULL,
  source_event_id text NOT NULL,
  event_type text NOT NULL,
  principal_id text,
  session_id text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (event_time, event_id)
) PARTITION BY RANGE (event_time);
-- 启动阶段使用默认分区；正式日分区上线前必须先迁移覆盖范围内的数据。
CREATE TABLE soc.events_default PARTITION OF soc.events DEFAULT;
CREATE INDEX events_time_idx ON soc.events USING brin(event_time);
CREATE INDEX events_principal_time_idx ON soc.events(principal_id, event_time DESC);
CREATE INDEX events_session_time_idx ON soc.events(session_id, event_time DESC);

CREATE TABLE soc.entities (
  entity_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source text NOT NULL,
  entity_type text NOT NULL,
  external_id text NOT NULL,
  display_name text,
  UNIQUE (source, entity_type, external_id)
);
CREATE TABLE soc.relations (
  relation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_entity uuid NOT NULL REFERENCES soc.entities,
  target_entity uuid NOT NULL REFERENCES soc.entities,
  relation_type text NOT NULL,
  assertion_type text NOT NULL CHECK (assertion_type IN ('observed','rule_derived','hypothesis')),
  first_seen timestamptz NOT NULL,
  last_seen timestamptz NOT NULL,
  CHECK(last_seen >= first_seen)
);
CREATE INDEX ON soc.relations(source_entity, first_seen);
CREATE INDEX ON soc.relations(target_entity, first_seen);
CREATE TABLE soc.relation_evidence (
  relation_id uuid NOT NULL REFERENCES soc.relations,
  event_time timestamptz NOT NULL,
  event_id uuid NOT NULL,
  PRIMARY KEY(relation_id, event_time, event_id),
  FOREIGN KEY(event_time, event_id) REFERENCES soc.events(event_time, event_id)
);
CREATE TABLE soc.outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  event_type text NOT NULL,
  payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  delivered_at timestamptz,
  attempts integer NOT NULL DEFAULT 0
);
COMMENT ON SCHEMA soc IS 'Bootstrap only: runtime roles, authorization, migrations and response state machine pending; do not expose to production.';
