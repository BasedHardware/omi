-- Words that a deletion hid wait here to be asked for, apart from the session log. A chunk leaves that log with its
-- session, its conversation or its recording, whoever removes them. These rows go with the owner's account, when the
-- owner deletes the conversation of their session (hidden_speech_deletions), or when their words are shown.
CREATE TABLE hidden_speech (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    -- The chunk that brings the words back has this key, and their sound is a staged copy of its own under it.
    chunk_key text COLLATE "C" NOT NULL,
    -- The session that would have shown them. Words of one session come back as one conversation. No reference: that
    -- session may be erased.
    session_id text COLLATE "C" NOT NULL,
    -- The conversations that session wrote to.
    conversations text[] NOT NULL,
    capture_start_s double precision NOT NULL,
    capture_end_s double precision NOT NULL,
    received_at timestamptz NOT NULL,
    route text COLLATE "C" NOT NULL,
    object_uri text,
    object_generation bigint,
    metadata jsonb NOT NULL,
    result jsonb NOT NULL,
    hidden_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    hidden_until timestamptz NOT NULL,
    hidden_by text[] NOT NULL,
    -- All of the words lie in time that was surely deleted, without the clock margin.
    sure boolean NOT NULL,
    -- When the copy of the sound is looked at next. NULL when nothing is left to do for it.
    sound_due_at timestamptz,
    sound_wait_reason text,
    -- The owner deleted one of the conversations. The words are never shown again, and wait only to be erased.
    erase_asked_at timestamptz,
    erase_due_at timestamptz,
    erase_wait_reason text,
    PRIMARY KEY (uid, chunk_key),
    CHECK ((object_uri IS NULL) = (object_generation IS NULL))
);
CREATE INDEX hidden_speech_sound ON hidden_speech (sound_due_at) WHERE sound_due_at IS NOT NULL;
CREATE INDEX hidden_speech_erase ON hidden_speech (erase_due_at) WHERE erase_due_at IS NOT NULL;

-- The conversations that the owner deleted, for words that are hidden after the deletion. Only the owner's own delete
-- request writes here. A merge, a clean-up or a conversation that cannot be found does not.
CREATE TABLE hidden_speech_deletions (
    uid text COLLATE "C" NOT NULL REFERENCES queue_tenants(uid) ON DELETE CASCADE,
    conversation_id text COLLATE "C" NOT NULL,
    asked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (uid, conversation_id)
);
