package sessionstore

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

const chunkColumns = `c.uid,c.chunk_key,COALESCE(c.session_id,''),c.capture_start_s,c.capture_end_s,c.received_at,
c.state,COALESCE(c.route,''),COALESCE(c.object_uri,''),COALESCE(c.object_generation,0),
c.metadata,c.result,c.speech_seconds,c.paid`

func chunkFields(c *session.Chunk) []any {
	return []any{&c.UID, &c.Key, &c.SessionID, &c.CaptureStart, &c.CaptureEnd, &c.ReceivedAt,
		&c.State, &c.Route, &c.Object.URI, &c.Object.Generation, &c.Metadata, &c.Result, &c.SpeechSeconds, &c.Paid}
}

// ValidKey reports whether a chunk key has the expected digest format.
func ValidKey(key session.IdempotencyKey) bool {
	if len(key) != 64 {
		return false
	}
	raw, err := hex.DecodeString(string(key))
	return err == nil && hex.EncodeToString(raw) == string(key)
}

func lookup(ctx context.Context, db database, uid string, key session.IdempotencyKey) (session.Chunk, error) {
	var c session.Chunk
	err := db.QueryRow(ctx, "SELECT "+chunkColumns+" FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$2", uid, key).Scan(chunkFields(&c)...)
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrAbsent
	}
	return c, err
}

// Lookup loads a chunk by key within the admitted owner's scope.
func (s *Store) Lookup(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (session.Chunk, error) {
	if err := a.Err(); err != nil {
		return session.Chunk{}, err
	}
	return lookup(ctx, s.pool, a.Tenant(), key)
}

func validChunk(a queue.Admitting, c session.Chunk) bool {
	if c.UID != a.Tenant() || !ValidKey(c.Key) || !(c.CaptureEnd >= c.CaptureStart &&
		c.CaptureEnd-c.CaptureStart <= 7200) || math.IsInf(c.CaptureEnd, 0) || math.IsInf(c.CaptureStart, 0) ||
		(c.Metadata != nil && !json.Valid(c.Metadata)) {
		return false
	}
	switch c.State {
	case session.Silent:
		return c.Object == (session.ObjectRef{}) && c.Route == ""
	case session.Pending, session.Reserved, session.Complete, session.Failed:
		hasObject := c.Object.Generation > 0 && c.Object.URI != ""
		purgedReceipt := c.State == session.Failed && c.Object == (session.ObjectRef{})
		return c.CaptureEnd > c.CaptureStart && (hasObject || purgedReceipt) &&
			(c.Route == session.GPU || c.Route == session.Modulate || c.Route == session.Soniox)
	}
	return false
}

// Admit admits a single chunk with default upload details.
func (s *Store) Admit(ctx context.Context, a queue.Admitting, c session.Chunk) (session.Chunk, bool, error) {
	rows, inserted, err := s.AdmitUpload(ctx, a, c.Key.UploadID(), []session.Chunk{c}, session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		return session.Chunk{}, false, err
	}
	return rows[0], inserted, nil
}

// AdmitUpload records the upload and its chunks in one owner-scoped transaction.
func (s *Store) AdmitUpload(ctx context.Context, a queue.Admitting, handle string, chunks []session.Chunk, details session.UploadDetails) ([]session.Chunk, bool, error) {
	if err := a.Err(); err != nil {
		return nil, false, err
	}
	if handle == "" || len(chunks) == 0 || len(chunks) > 128 || details.Files < 1 ||
		(details.Lane != "fresh" && details.Lane != "backfill") {
		return nil, false, session.ErrInvalid
	}
	for _, c := range chunks {
		if !validChunk(a, c) {
			return nil, false, session.ErrInvalid
		}
	}
	var out admittedUpload
	uid := a.Tenant()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var err error
		out, err = s.recordUpload(ctx, tx, uid, handle, chunks, details)
		return err
	})
	if err == nil && out.silent > 0 && s.ObserveCompleted != nil {
		s.ObserveCompleted("silent", out.silent)
	}
	return out.chunks, out.inserted && err == nil, err
}

type admittedUpload struct {
	chunks   []session.Chunk
	inserted bool
	silent   int
}

func (s *Store) recordUpload(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails) (admittedUpload, error) {
	var out admittedUpload
	if err := s.lockAdmission(ctx, tx, uid); err != nil {
		return out, err
	}
	var sealed bool
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_engine_seals
		WHERE uid=$1 AND sealed_through>=$2)`, uid, details.EngineEpoch).Scan(&sealed); err != nil {
		return out, err
	}
	if sealed {
		return out, queue.ErrState
	}
	if details.ContentID != "" {
		var err error
		chunks, err = completeExternalManifest(ctx, tx, uid, handle, chunks, details)
		if err != nil || len(chunks) == 0 {
			return out, err
		}
	}
	out.chunks = make([]session.Chunk, 0, len(chunks))
	for _, c := range chunks {
		row, fresh, err := admitChunk(ctx, tx, handle, c, details)
		if err != nil {
			return out, err
		}
		out.chunks = append(out.chunks, row)
		out.inserted = out.inserted || fresh
		if fresh && row.State == session.Silent {
			out.silent++
		}
	}
	return out, nil
}

func (s *Store) lockAdmission(ctx context.Context, tx pgx.Tx, uid string) error {
	// The transaction also holds the erasure barrier on its own connection.
	// Losing the outer scope's connection cannot resurrect an erased owner.
	var held bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared(hashtextextended($1,447119))",
		uid).Scan(&held); err != nil {
		return err
	}
	if !held {
		return queue.ErrState
	}
	if err := s.queue.EnqueueBatchTx(ctx, tx, uid, nil); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", uid); err != nil {
		return err
	}
	var refused bool
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)`, uid).Scan(&refused); err != nil {
		return err
	}
	if refused {
		return queue.ErrErased
	}
	return nil
}

func admitChunk(ctx context.Context, tx pgx.Tx, handle string, c session.Chunk, details session.UploadDetails) (session.Chunk, bool, error) {
	out, err := lookup(ctx, tx, c.UID, c.Key)
	switch {
	case err == nil:
		_, writeErr := tx.Exec(ctx, `UPDATE session_chunks SET upload_ids=array_append(upload_ids,$3),
 upload_details=upload_details||jsonb_build_object($3::text,jsonb_build_array($4::int,$5::text))
			WHERE uid=$1 AND chunk_key=$2 AND NOT upload_ids @> ARRAY[$3::text]`, c.UID, c.Key, handle, details.Files, details.Lane)
		return out, false, writeErr
	case !errors.Is(err, session.ErrAbsent):
		return session.Chunk{}, false, err
	}
	if c.State != session.Pending && c.State != session.Silent {
		return session.Chunk{}, false, session.ErrInvalid
	}
	c.SessionID = ""
	if c.State == session.Pending {
		if bindErr := bindSession(ctx, tx, &c); bindErr != nil {
			return session.Chunk{}, false, bindErr
		}
	}
	err = tx.QueryRow(ctx, `INSERT INTO session_chunks AS c
		(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,metadata,upload_ids,upload_details,allowance_deadline)
		VALUES ($1,$2,NULLIF($3,''),$4,$5,$6,NULLIF($7,''),NULLIF($8,''),NULLIF($9::bigint,0),$10,ARRAY[$11::text],jsonb_build_object($11::text,jsonb_build_array($12::int,$13::text)),
 CASE WHEN $6='pending' AND $7='gpu' AND NOT COALESCE($10::jsonb->>'funding'='byok',false)
 AND (SELECT entitlement_check_at IS NOT NULL FROM queue_tenants WHERE uid=$1)
 THEN statement_timestamp()+interval '7 days' END)
		RETURNING `+chunkColumns, c.UID, c.Key, c.SessionID, c.CaptureStart, c.CaptureEnd,
		c.State, c.Route, c.Object.URI, c.Object.Generation, c.Metadata, handle, details.Files, details.Lane).Scan(chunkFields(&out)...)
	return out, err == nil, err
}

func bindSession(ctx context.Context, tx pgx.Tx, c *session.Chunk) error {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return session.ErrInvalid
	}
	target := meta.ConversationID
	if meta.UntrustedCapture {
		target = ""
	}
	gap := session.CaptureGap.Seconds()
	rows, err := tx.Query(ctx, `SELECT session_id,capture_start_s,capture_end_s FROM sessions
		WHERE uid=$1 AND empty_at IS NULL AND
        (($4<>'' AND (target_conversation_id=$4 OR conversation_id=$4))
         OR ($4='' AND target_conversation_id='' AND capture_start_s<=$2 AND capture_end_s>=$3))
        ORDER BY (conversation_id=$4) DESC NULLS LAST, session_id`,
		c.UID, c.CaptureEnd+gap, c.CaptureStart-gap, target)
	if err != nil {
		return err
	}
	candidates, err := pgx.CollectRows(rows, pgx.RowToStructByPos[rules.CaptureRange])
	if err != nil {
		return err
	}
	id := rules.SelectSession(c.CaptureStart, c.CaptureEnd, gap, candidates)
	if target != "" && len(candidates) > 0 {
		id = candidates[0].ID
	}
	if id == "" {
		id = "bss_" + string(c.Key)
	}
	c.SessionID = id
	// Keep matching deleted intervals as tombstones. A late upload cannot create
	// another conversation for this session.
	var deleted bool
	err = tx.QueryRow(ctx, `INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,target_conversation_id)
		VALUES ($1,$2,$3,$4,$5)
		ON CONFLICT (uid,session_id) DO UPDATE SET
		  capture_start_s=LEAST(sessions.capture_start_s,excluded.capture_start_s),
		  capture_end_s=GREATEST(sessions.capture_end_s,excluded.capture_end_s),
		  last_chunk_at=clock_timestamp()
		RETURNING deleted_at IS NOT NULL`, c.UID, id, c.CaptureStart, c.CaptureEnd, target).Scan(&deleted)
	if err == nil && deleted {
		return session.ErrDeleted
	}
	return err
}
