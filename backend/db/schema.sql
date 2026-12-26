-- Shop Assistant database. Every table that holds store data carries tenant_id.
-- Applied by `python -m app.db.setup`; safe to run again (IF NOT EXISTS).

-- Needs the pgvector extension: document passages are also searched by meaning, through
-- an embedding. app/db/setup.py turns it on before this file runs.

CREATE TABLE IF NOT EXISTS tenants (
  id                        BIGSERIAL PRIMARY KEY,
  public_id                 TEXT NOT NULL UNIQUE,
  name                      TEXT NOT NULL,
  currency                  TEXT NOT NULL,
  allowed_origin            TEXT NOT NULL,
  status                    TEXT NOT NULL DEFAULT 'setup' CHECK (status IN ('setup', 'active')),
  policy                    JSONB,
  policy_sources            JSONB,
  policy_suggestions        JSONB,
  connector_type            TEXT NOT NULL DEFAULT 'support-api',
  api_base_url              TEXT NOT NULL,
  api_key_encrypted         TEXT NOT NULL,
  identity_secret_encrypted TEXT NOT NULL,
  created_at                TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS operators (
  id            BIGSERIAL PRIMARY KEY,
  tenant_id     BIGINT NOT NULL UNIQUE REFERENCES tenants(id) ON DELETE CASCADE,
  name          TEXT NOT NULL,
  email         TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS sessions (
  id          TEXT PRIMARY KEY,           -- sha256 of the cookie value
  tenant_id   BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  operator_id BIGINT NOT NULL REFERENCES operators(id) ON DELETE CASCADE,
  expires_at  TIMESTAMPTZ NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Failed log ins per email. Not store data: it exists before any tenant is known.
CREATE TABLE IF NOT EXISTS login_attempts (
  email        TEXT PRIMARY KEY,
  failures     INT NOT NULL DEFAULT 0,
  locked_until TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS conversations (
  id                   UUID PRIMARY KEY,
  tenant_id            BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  secret_hash          TEXT NOT NULL,
  status               TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'needs_human', 'closed')),
  customer_id          TEXT,
  customer_name        TEXT,
  verified_by          TEXT CHECK (verified_by IN ('token', 'email_order')),
  failed_verifications INT NOT NULL DEFAULT 0,
  handoff_summary      TEXT,
  busy_until           TIMESTAMPTZ,       -- the conversation lock
  created_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS conversations_tenant ON conversations (tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS actions (
  id              UUID PRIMARY KEY,
  tenant_id       BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  customer_id     TEXT NOT NULL,
  kind            TEXT NOT NULL CHECK (kind IN ('refund', 'cancel', 'address_change')),
  order_id        TEXT NOT NULL,
  details         JSONB NOT NULL,         -- amount, currency, reason, address
  needs_approval  BOOLEAN NOT NULL DEFAULT FALSE,
  approval_reason TEXT,
  status          TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN
                    ('proposed', 'executed', 'failed', 'cancelled', 'expired', 'pending_approval', 'rejected')),
  policy_decision JSONB,
  decided_by      BIGINT REFERENCES operators(id),
  operator_note   TEXT,
  result          JSONB,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS actions_conversation ON actions (tenant_id, conversation_id);
CREATE INDEX IF NOT EXISTS actions_pending ON actions (tenant_id, created_at) WHERE status = 'pending_approval';

CREATE TABLE IF NOT EXISTS messages (
  id              BIGSERIAL PRIMARY KEY,
  tenant_id       BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role            TEXT NOT NULL CHECK (role IN ('customer', 'agent', 'operator', 'system')),
  text            TEXT NOT NULL,
  action_id       UUID REFERENCES actions(id),
  created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages (tenant_id, conversation_id, id);

-- The exact exchange with the model. Rows are only ever inserted.
CREATE TABLE IF NOT EXISTS transcript_entries (
  id              BIGSERIAL PRIMARY KEY,
  tenant_id       BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  content         JSONB NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS transcript_conversation ON transcript_entries (tenant_id, conversation_id, id);

CREATE TABLE IF NOT EXISTS documents (
  id          BIGSERIAL PRIMARY KEY,
  tenant_id   BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  file_name   TEXT NOT NULL,
  size_bytes  INT NOT NULL,
  page_count  INT NOT NULL,
  content     BYTEA NOT NULL,
  uploaded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS document_passages (
  id          BIGSERIAL PRIMARY KEY,
  tenant_id   BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  page        INT NOT NULL,
  position    INT NOT NULL,
  text        TEXT NOT NULL,
  -- How many words at the start of `text` repeat the end of the passage before it.
  overlap_words INT NOT NULL DEFAULT 0,
  search      TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
  -- NULL when the embedding service was unavailable at upload; such a passage is
  -- still found by its words. `python -m scripts.embed_passages` fills the gaps.
  embedding   vector(768)
);
-- For databases created before passages had an overlap and an embedding.
ALTER TABLE document_passages ADD COLUMN IF NOT EXISTS overlap_words INT NOT NULL DEFAULT 0;
ALTER TABLE document_passages ADD COLUMN IF NOT EXISTS embedding vector(768);
CREATE INDEX IF NOT EXISTS passages_search ON document_passages USING GIN (search);
CREATE INDEX IF NOT EXISTS passages_document ON document_passages (tenant_id, document_id, page, position);

CREATE TABLE IF NOT EXISTS activity_log (
  id              BIGSERIAL PRIMARY KEY,
  tenant_id       BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id UUID REFERENCES conversations(id) ON DELETE CASCADE,
  action_id       UUID REFERENCES actions(id) ON DELETE SET NULL,
  customer_id     TEXT,
  tool            TEXT NOT NULL,
  inputs          JSONB NOT NULL DEFAULT '{}',
  decision        TEXT,
  result          TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS activity_tenant ON activity_log (tenant_id, id DESC);

-- One row per model call, for the per-store cap on calls per minute.
CREATE TABLE IF NOT EXISTS model_calls (
  id         BIGSERIAL PRIMARY KEY,
  tenant_id  BIGINT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS model_calls_recent ON model_calls (tenant_id, created_at);
