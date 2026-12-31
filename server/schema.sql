CREATE TABLE IF NOT EXISTS docs (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  title      text        NOT NULL,
  edit_token text        NOT NULL UNIQUE,
  view_token text        NOT NULL UNIQUE,
  head       bigint      NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);
-- Append-only log. The text is always rebuilt from it, so nothing is ever overwritten.
CREATE TABLE IF NOT EXISTS batches (
  doc_id     bigint      NOT NULL REFERENCES docs ON DELETE CASCADE,
  seq        bigint      NOT NULL,
  bid        text        NOT NULL,
  site       text        NOT NULL,
  ops        jsonb       NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (doc_id, seq),
  UNIQUE (doc_id, bid)
);
