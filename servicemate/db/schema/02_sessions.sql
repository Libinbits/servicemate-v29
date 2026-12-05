CREATE TABLE IF NOT EXISTS sessions (
  session_id   TEXT PRIMARY KEY,
  customer_id  TEXT NOT NULL,
  session_date TEXT NOT NULL,
  started_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  state_json   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_customer ON sessions(customer_id, updated_at);
