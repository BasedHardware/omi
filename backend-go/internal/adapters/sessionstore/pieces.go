package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// PieceState is what this service knows about one piece of a recording.
type PieceState string

const (
	// PieceText is speech whose words are written to the conversation.
	PieceText PieceState = "text"
	// PieceSilence was admitted without speech and never recognized.
	PieceSilence PieceState = "silence"
	// PieceNoWords was recognized and has no words.
	PieceNoWords PieceState = "no_words"
	// PieceWorking waits for recognition, for allowance or for its words to be written.
	PieceWorking PieceState = "working"
	// PieceFailed ended without a result.
	PieceFailed PieceState = "failed"
	// PieceUnknown may hold this recording's audio, but its time, its conversation or its end is not certain.
	PieceUnknown PieceState = "unknown"
)

// PieceWindow is one conversation's stretch of the capture clock. Source and Device are the conversation's
// own source and client_device_id. Device is empty when it has none.
type PieceWindow struct {
	Conversation, Source, Device string
	Start, End                   float64
}

// Piece is one admitted chunk without its words or its audio.
type Piece struct {
	Key   session.IdempotencyKey `json:"key"`
	Start float64                `json:"start"`
	End   float64                `json:"end"`
	State PieceState             `json:"state"`
}

// piecesSQL reads the owner's chunks inside the window, whatever conversation has them, plus the chunks of
// this conversation whose capture time is a guess and so may belong inside. No chunk is longer than two hours.
//
// A silent chunk has no session, and a session without words may have no conversation. Such a chunk belongs
// to the conversation it named, or to the recording that the same source and device made at that time. Audio
// of another device is left out: it cannot be this recording.
const piecesSQL = `WITH found AS MATERIALIZED (
	SELECT c.chunk_key FROM session_chunks c
	WHERE c.uid=$1 AND c.capture_start_s>$5::float8-7200 AND c.capture_start_s<$6 AND c.capture_end_s>$5
	UNION
	SELECT c.chunk_key FROM sessions s JOIN session_chunks c USING(uid,session_id)
	WHERE s.uid=$1 AND (s.conversation_id=$2 OR s.target_conversation_id=$2) AND c.metadata->'untrusted_capture'='true'::jsonb
), piece AS (
	SELECT c.chunk_key,c.capture_start_s,c.capture_end_s,c.state,c.result IS NULL AS wordless,COALESCE(c.result_revision,0) AS revision,
		s.deleted_at,s.flushed,s.conversation_id AS bound,
		COALESCE(NULLIF(s.conversation_id,''),NULLIF(s.target_conversation_id,''),NULLIF(c.metadata->>'conversation_id',''),
			NULLIF(c.metadata->>'device_target',''),'') AS card,
		COALESCE(c.metadata->>'source','') AS source,
		COALESCE(c.metadata->>'client_device_id','') AS device,
		COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false) AS guessed,
		COALESCE(c.metadata ? 'phone_retry_blocked',false) AS refused
	FROM found f JOIN session_chunks c ON c.uid=$1 AND c.chunk_key=f.chunk_key
	LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
)
SELECT chunk_key,capture_start_s,capture_end_s,CASE
	WHEN guessed OR refused OR deleted_at IS NOT NULL OR NOT (card=$2 OR card='' AND source=$3 AND device=$4 AND device<>'') THEN 'unknown'
	WHEN state='silent' THEN 'silence'
	WHEN state='failed' THEN 'failed'
	WHEN state='complete' AND wordless THEN 'no_words'
	WHEN state='complete' AND bound=$2 AND flushed>0 AND revision<=flushed THEN 'text'
	ELSE 'working' END
FROM piece WHERE chunk_key>$7 AND NOT (card<>$2 AND device<>$4 AND device<>'' AND $4<>'')
ORDER BY chunk_key LIMIT $8`

// Pieces returns a page of the admitted chunks that can hold audio of the window, in key order.
func (s *Store) Pieces(ctx context.Context, a queue.Admitting, w PieceWindow, after session.IdempotencyKey, limit int) ([]Piece, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, piecesSQL, a.Tenant(), w.Conversation, w.Source, w.Device, w.Start, w.End, after, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[Piece])
}
