-- Set when a session's conversation stops taking new speech. Later audio binds to another session.
ALTER TABLE sessions ADD COLUMN closed_at timestamptz;
