CREATE TABLE IF NOT EXISTS session_owner_privacy (
    uid text COLLATE "C" PRIMARY KEY,
    revision timestamptz NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 0),
    memo_token text NOT NULL,
    refused boolean NOT NULL,
    deleting boolean NOT NULL CHECK (NOT deleting OR refused)
);
