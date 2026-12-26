-- The ledger statements of backend/scripts/mark_go_session_audio.py. That script and audio_marks_test.go split this
-- file at the "name" lines, so the test runs exactly what the script sends. Every statement but owners and others
-- takes one JSON array. "Unsettled" repeats unsavedAudio in audio.go, but only for pieces no save has looked at.
-- A piece that is due for erasure or already erased is taken as the owner's wish: its recording is never marked, even
-- when they have allowed storage again since. An older worker could also erase a piece whose result was delivered twice.

-- name: owners
-- Owners with a published recording that owes nothing. Reads the whole sessions table.
SELECT DISTINCT uid FROM sessions
WHERE audio_retry_at IS NULL AND deleted_at IS NULL AND kind='external_upload' AND conversation_id<>'' AND flushed>0
ORDER BY uid

-- name: list
-- $1 is owners. One row per recording: whether a piece is due for erasure or erased, and the staged object of each
-- unsettled piece as key#generation, NULL for an object of another name.
SELECT s.uid,s.session_id,s.conversation_id,
	EXISTS (SELECT FROM session_chunks e WHERE e.uid=s.uid AND e.session_id=s.session_id
		AND (e.staging_purge_at IS NOT NULL OR e.state='complete' AND e.object_uri IS NULL)),
	array_agg(CASE WHEN c.object_uri LIKE '%/'||c.chunk_key||'/audio' THEN c.chunk_key||'#'||c.object_generation END ORDER BY c.chunk_key)
FROM jsonb_array_elements_text($1::jsonb) AS o(uid) JOIN sessions s ON s.uid=o.uid
JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
WHERE s.audio_retry_at IS NULL AND s.deleted_at IS NULL AND s.kind='external_upload' AND s.conversation_id<>'' AND s.flushed>0
	AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND (p.refused OR p.deleting))
	AND c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
	AND COALESCE(c.result_revision,0)<=s.flushed AND c.audio_state IS NULL
GROUP BY 1,2,3,4

-- name: mark
-- $1 is [{uid,session,at}]. Marks what still qualifies and returns it. A repeat changes nothing.
WITH due AS (
	SELECT s.uid,s.session_id,r.at FROM jsonb_to_recordset($1::jsonb) AS r(uid text,session text,at timestamptz)
	JOIN sessions s ON s.uid=r.uid AND s.session_id=r.session
	WHERE s.audio_retry_at IS NULL AND s.deleted_at IS NULL AND s.kind='external_upload' AND s.conversation_id<>'' AND s.flushed>0
		AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND (p.refused OR p.deleting))
		AND EXISTS (SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
			AND c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
			AND COALESCE(c.result_revision,0)<=s.flushed AND c.audio_state IS NULL)
		AND NOT EXISTS (SELECT FROM session_chunks e WHERE e.uid=s.uid AND e.session_id=s.session_id
			AND (e.staging_purge_at IS NOT NULL OR e.state='complete' AND e.object_uri IS NULL))
	ORDER BY s.uid,s.session_id FOR NO KEY UPDATE OF s SKIP LOCKED
)
UPDATE sessions s SET audio_retry_at=due.at,audio_mark_at=due.at,audio_mark_tries=0
FROM due WHERE s.uid=due.uid AND s.session_id=due.session_id
RETURNING s.uid,s.session_id

-- name: undo
-- $1 is [{uid,session,at}]. Empties the marks that nobody holds, also those that were taken and came back, and returns
-- them with true. With false: marks that are taken now, so their save may be running. What a recording owes by itself,
-- because it was published after its mark, is in neither.
WITH marked AS (
	SELECT s.uid,s.session_id,s.audio_retry_at=r.at OR s.audio_retry_at<=statement_timestamp() AS free
	FROM jsonb_to_recordset($1::jsonb) AS r(uid text,session text,at timestamptz)
	JOIN sessions s ON s.uid=r.uid AND s.session_id=r.session
	WHERE s.audio_mark_at IS NOT NULL AND s.audio_retry_at IS NOT NULL AND s.deleted_at IS NULL FOR NO KEY UPDATE OF s
), undone AS (
	UPDATE sessions s SET audio_retry_at=NULL,audio_mark_at=NULL FROM marked m
	WHERE s.uid=m.uid AND s.session_id=m.session_id AND m.free
)
SELECT uid,session_id,free FROM marked

-- name: erasing
-- $1 is [{uid,session,at}]. Those the save must not get any more: storage is off, or it was, so a piece is due for
-- erasure or erased. "list" and "mark" have the same conditions.
SELECT s.uid,s.session_id FROM jsonb_to_recordset($1::jsonb) AS r(uid text,session text,at timestamptz)
JOIN sessions s ON s.uid=r.uid AND s.session_id=r.session
WHERE EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND (p.refused OR p.deleting))
	OR EXISTS (SELECT FROM session_chunks e WHERE e.uid=s.uid AND e.session_id=s.session_id
		AND (e.staging_purge_at IS NOT NULL OR e.state='complete' AND e.object_uri IS NULL))

-- name: poll
-- $1 is [{uid,session,at}]. Where each recording stands, and its pieces with text by state. "returned" was taken and not
-- saved, and waits again. "renewed" was published after its mark, so it owes the save by itself.
SELECT r.uid,r.session,CASE
	WHEN s.uid IS NULL OR s.deleted_at IS NOT NULL THEN 'gone'
	WHEN s.audio_retry_at=r.at THEN 'waiting'
	WHEN s.audio_retry_at IS NOT NULL AND s.audio_mark_at IS NULL THEN 'renewed'
	WHEN s.audio_retry_at<=statement_timestamp() THEN 'returned'
	WHEN s.audio_retry_at IS NOT NULL THEN 'taken'
	WHEN p.pieces ? 'unsettled' THEN 'unmarked'
	ELSE 'settled' END,COALESCE(p.pieces,'{}')
FROM jsonb_to_recordset($1::jsonb) AS r(uid text,session text,at timestamptz)
LEFT JOIN sessions s ON s.uid=r.uid AND s.session_id=r.session
LEFT JOIN LATERAL (SELECT jsonb_object_agg(state,n) AS pieces FROM (
	SELECT COALESCE(c.audio_state,'unsettled') AS state,count(*) AS n FROM session_chunks c
	WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state='complete' AND c.result IS NOT NULL
		AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false) AND COALESCE(c.result_revision,0)<=s.flushed
	GROUP BY 1) states) p ON true

-- name: others
-- Every recording that owes a save, marked ones included, and the time a mark gets: the database's, so that no mark lies
-- in the future, where text published meanwhile would not move it. Reads the whole sessions table: at most once a minute.
SELECT count(*),statement_timestamp()::text FROM sessions WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL
