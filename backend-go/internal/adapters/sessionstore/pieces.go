package sessionstore

import (
	"context"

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
	// PieceNoWords came back without words and with less than two seconds of measured speech. That includes a
	// chunk whose recognition failed for good with less than a second of it (HandoverGPU).
	PieceNoWords PieceState = "no_words"
	// PieceSpeechNoText came back without words although two seconds of speech or more were measured.
	PieceSpeechNoText PieceState = "speech_no_text"
	// PieceWorking waits for recognition, for allowance or for its words to be written.
	PieceWorking PieceState = "working"
	// PieceFailed ended without a result.
	PieceFailed PieceState = "failed"
	// PieceUnknown may hold this recording's audio, but its time, its conversation or its end is not certain,
	// or its words were withheld, could not be read or may not have been taken.
	PieceUnknown PieceState = "unknown"
	// pieceCrowded is the one row of a question that would read too many sessions.
	pieceCrowded PieceState = "crowded"
)

// pieceSessions is how many sessions of one owner may overlap one stretch. A phone and a few other devices
// record at a time.
const pieceSessions = 32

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

// piecesSQL reads the owner's chunks inside the window, whatever conversation has them. No chunk is longer
// than two hours, and a session's range covers all its chunks. A chunk whose capture time is a guess is found
// only where the guess falls. Every step stops at a limit, except that near walks the owner's older sessions
// in the index, as the admission of every chunk does (sessionCandidatesSQL).
//
// A silent chunk has no session, and a session without words may have no conversation. Such a chunk belongs
// to the conversation that it, or any chunk of its session, named or was matched to. If none is named, it
// belongs to the recording that the same source and device made at that time. A live session without a
// conversation had one and lost it. Audio of another device has an empty state: it cannot be this recording,
// unless something named or aimed it here. A phone retry that came back empty does not prove silence. A
// native recording keeps a corrected or translated line instead of the recognized words (ReplaceRecord), and
// its session does not say so. A session that was closed with a result older than result_revision does not say
// whether that result was written.
const piecesSQL = `WITH near AS MATERIALIZED (
	SELECT session_id FROM sessions WHERE uid=$1 AND capture_start_s<$6 AND capture_end_s>$5 LIMIT $8::int+1
), found AS MATERIALIZED (
	(SELECT c.chunk_key,c.session_id FROM session_chunks c WHERE c.uid=$1 AND c.session_id IS NULL
		AND c.capture_start_s>$5::float8-7200 AND c.capture_start_s<$6 AND c.capture_end_s>$5 LIMIT $7)
	UNION
	(SELECT c.chunk_key,c.session_id FROM near JOIN session_chunks c ON c.uid=$1 AND c.session_id=near.session_id
		AND c.capture_start_s>$5::float8-7200 AND c.capture_start_s<$6 AND c.capture_end_s>$5
		WHERE (SELECT count(*) FROM near)<=$8 LIMIT $7)
), named AS MATERIALIZED (
	SELECT s.session_id,min(NULLIF(name,'')) AS first,max(NULLIF(name,'')) AS last,bool_or(name=$2) AS ours,max(c.position)>=$7 AS unread
	FROM (SELECT DISTINCT session_id FROM found) f JOIN sessions s ON s.uid=$1 AND s.session_id=f.session_id
	CROSS JOIN LATERAL (SELECT metadata,row_number() OVER () AS position FROM (
		SELECT metadata FROM session_chunks WHERE uid=$1 AND session_id=s.session_id LIMIT $7) sibling) c
	CROSS JOIN LATERAL (VALUES (c.metadata->>'conversation_id'),(c.metadata->>'device_target')) names(name)
	WHERE COALESCE(s.conversation_id,'')='' AND s.target_conversation_id=''
	GROUP BY s.session_id
), piece AS (
	SELECT c.chunk_key,c.capture_start_s,c.capture_end_s,c.state,c.result,c.result_revision,c.metadata,c.speech_seconds,
		s.deleted_at,s.live,s.kind,s.revision,s.flushed,s.conversation_id AS bound,s.closed_at IS NOT NULL AS closed,
		COALESCE(n.unread,false) AS unread,
		COALESCE(NULLIF(s.conversation_id,''),NULLIF(s.target_conversation_id,''),n.first,
			LEAST(NULLIF(c.metadata->>'conversation_id',''),NULLIF(c.metadata->>'device_target',''))) AS first,
		COALESCE(NULLIF(s.conversation_id,''),NULLIF(s.target_conversation_id,''),n.last,
			GREATEST(NULLIF(c.metadata->>'conversation_id',''),NULLIF(c.metadata->>'device_target',''))) AS last,
		$2 IN (COALESCE(s.conversation_id,''),COALESCE(s.target_conversation_id,''),
			COALESCE(c.metadata->>'conversation_id',''),COALESCE(c.metadata->>'device_target','')) OR COALESCE(n.ours,false) AS ours,
		COALESCE(c.metadata ? 'phone_retry',false) AS retried,
		COALESCE(c.metadata ? 'speech_detected_no_text',false) AS heard,
		COALESCE(c.metadata->>'source','') AS source,
		COALESCE(c.metadata->>'client_device_id','') AS device,
		COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false) AS guessed,
		COALESCE(c.metadata ? 'phone_retry_blocked',false) AS refused
	FROM found f JOIN session_chunks c ON c.uid=$1 AND c.chunk_key=f.chunk_key
	LEFT JOIN sessions s ON s.uid=$1 AND s.session_id=c.session_id
	LEFT JOIN named n ON n.session_id=c.session_id
), judged AS (
	SELECT chunk_key,capture_start_s,capture_end_s,metadata,result,speech_seconds,CASE
		WHEN NOT ours AND device<>$4 AND device<>'' AND $4<>'' THEN ''
		WHEN unread OR guessed OR refused OR deleted_at IS NOT NULL THEN 'unknown'
		WHEN NOT (first IS NOT NULL AND first=$2 AND last=$2
			OR first IS NULL AND live IS NOT TRUE AND source=$3 AND device=$4 AND device<>'') THEN 'unknown'
		WHEN state='silent' THEN 'silence'
		WHEN state='failed' THEN 'failed'
		WHEN state<>'complete' THEN 'working'
		WHEN result IS NULL THEN CASE WHEN ($9 AND kind='native_record') OR result_revision IS NOT NULL OR retried THEN 'unknown'
			WHEN heard THEN 'speech_no_text' ELSE 'no_words' END
		WHEN bound=$2 AND flushed>0 AND COALESCE(result_revision<=flushed,revision=flushed)
			THEN CASE WHEN kind='native_record' OR closed AND result_revision IS NULL THEN 'unknown' ELSE 'text' END
		ELSE 'working' END AS answer
	FROM piece
)
SELECT chunk_key,capture_start_s,capture_end_s,answer,
	CASE WHEN answer='text' THEN metadata END,CASE WHEN answer='text' THEN result END,speech_seconds
FROM judged UNION ALL SELECT '',0,0,'crowded',NULL,NULL,0 WHERE (SELECT count(*) FROM near)>$8
ORDER BY capture_start_s,chunk_key`

// Pieces returns the admitted chunks that can hold audio of the window, in capture order and as of one
// moment. It returns false when there are more than limit, or too many sessions at a time: ask for a shorter
// window. Publication leaves out a result it cannot read, so readable must confirm every chunk that counts as
// text.
func (s *Store) Pieces(ctx context.Context, a queue.Admitting, w PieceWindow, limit int, readable func(session.Chunk) bool) ([]Piece, bool, error) {
	if err := a.Err(); err != nil {
		return nil, false, err
	}
	rows, err := s.pool.Query(ctx, piecesSQL, a.Tenant(), w.Conversation, w.Source, w.Device, w.Start, w.End, limit+1, pieceSessions, s.FinishUnavailable)
	if err != nil {
		return nil, false, err
	}
	defer rows.Close()
	pieces, seen := []Piece{}, 0
	for rows.Next() {
		c := session.Chunk{UID: a.Tenant()}
		var state PieceState
		if err = rows.Scan(&c.Key, &c.CaptureStart, &c.CaptureEnd, &state, &c.Metadata, &c.Result, &c.SpeechSeconds); err != nil {
			return nil, false, err
		}
		if seen++; seen > limit || state == pieceCrowded {
			return nil, false, nil
		}
		if state == PieceText && !readable(c) {
			state = PieceUnknown
		}
		if state != "" {
			pieces = append(pieces, Piece{Key: c.Key, Start: c.CaptureStart, End: c.CaptureEnd, State: state})
		}
	}
	return pieces, true, rows.Err()
}
