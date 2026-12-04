CREATE TABLE IF NOT EXISTS session_privacy_refresh (
    singleton boolean PRIMARY KEY CHECK (singleton),
    due_at timestamptz NOT NULL
);
INSERT INTO session_privacy_refresh VALUES (true, clock_timestamp()) ON CONFLICT DO NOTHING;
