BEGIN;
CREATE TABLE IF NOT EXISTS soc.skills (
 skill_id text PRIMARY KEY, title text NOT NULL, revision text NOT NULL, source_url text NOT NULL,
 retrieved_at timestamptz NOT NULL, content_sha256 text NOT NULL, license text NOT NULL,
 reviewer text NOT NULL, reviewed_at timestamptz NOT NULL, permissions jsonb NOT NULL,
 dependencies jsonb NOT NULL, adaptation text NOT NULL, approval_state text NOT NULL CHECK (approval_state IN ('approved','quarantined')),
 content text NOT NULL
);
CREATE TABLE IF NOT EXISTS soc.investigations (
 investigation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), run_id uuid NOT NULL UNIQUE,
 skill_id text NOT NULL REFERENCES soc.skills(skill_id), skill_revision text NOT NULL,
 state text NOT NULL CHECK (state IN ('queued','running','succeeded','failed','unavailable')),
 question text NOT NULL, sources jsonb NOT NULL, from_time timestamptz NOT NULL, to_time timestamptz NOT NULL,
 claims jsonb NOT NULL DEFAULT '[]', evidence_refs jsonb NOT NULL DEFAULT '[]', tool_receipts jsonb NOT NULL DEFAULT '[]',
 model_receipts jsonb NOT NULL DEFAULT '{}', error_code text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO soc.schema_migrations(version) VALUES ('011_skills_investigations') ON CONFLICT DO NOTHING;
COMMIT;
