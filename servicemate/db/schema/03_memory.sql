CREATE TABLE IF NOT EXISTS memory_facts (
  customer_id    TEXT NOT NULL,
  key            TEXT NOT NULL,
  value          TEXT NOT NULL,
  kind           TEXT NOT NULL,
  consent        INTEGER NOT NULL,
  source_session TEXT NOT NULL,
  created_date   TEXT NOT NULL,
  updated_date   TEXT NOT NULL,
  PRIMARY KEY (customer_id, key)
);

CREATE TABLE IF NOT EXISTS session_summaries (
  session_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  summary TEXT NOT NULL
);
