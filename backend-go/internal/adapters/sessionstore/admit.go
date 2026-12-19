package sessionstore

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

const chunkColumns = `c.uid,c.chunk_key,COALESCE(c.session_id,''),c.capture_start_s,c.capture_end_s,c.received_at,
c.state,COALESCE(c.route,''),COALESCE(c.object_uri,''),COALESCE(c.object_generation,0),
c.metadata,c.result,c.speech_seconds,c.paid,c.kind`

func chunkFields(c *session.Chunk) []any {
	return []any{&c.UID, &c.Key, &c.SessionID, &c.CaptureStart, &c.CaptureEnd, &c.ReceivedAt,
		&c.State, &c.Route, &c.Object.URI, &c.Object.Generation, &c.Metadata, &c.Result, &c.SpeechSeconds, &c.Paid, &c.Kind}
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

func validateChunk(a queue.Admitting, c session.Chunk) error {
	if c.UID != a.Tenant() || !ValidKey(c.Key) || !(c.CaptureEnd >= c.CaptureStart &&
		c.CaptureEnd-c.CaptureStart <= 7200) || math.IsInf(c.CaptureEnd, 0) || math.IsInf(c.CaptureStart, 0) ||
		(c.Metadata != nil && !json.Valid(c.Metadata)) {
		return session.ErrStoreChunk
	}
	switch c.State {
	case session.Silent:
		if c.Object != (session.ObjectRef{}) || c.Route != "" {
			return session.ErrChunkSilent
		}
		return nil
	case session.Pending, session.Reserved, session.Complete, session.Failed:
		hasObject := c.Object.Generation > 0 && c.Object.URI != ""
		purgedReceipt := c.State == session.Failed && c.Object == (session.ObjectRef{})
		if !(c.CaptureEnd > c.CaptureStart && (hasObject || purgedReceipt) &&
			(c.Route == session.GPU || c.Route == session.Modulate || c.Route == session.Soniox)) {
			return session.ErrChunkObject
		}
		return nil
	}
	return session.ErrChunkUnknownState
}

// Admit admits a single chunk with default upload details.
func (s *Store) Admit(ctx context.Context, a queue.Admitting, c session.Chunk) (session.Chunk, bool, error) {
	rows, inserted, err := s.AdmitUpload(ctx, a, c.Key.UploadID(), []session.Chunk{c}, session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		return session.Chunk{}, false, err
	}
	return rows[0], inserted, nil
}

// The signed BYOK decision and silent receipts do not depend on platform billing.
func requiresPlan(chunks []session.Chunk) bool {
	for _, c := range chunks {
		if c.State != session.Pending {
			continue
		}
		var meta session.Metadata
		if json.Unmarshal(c.Metadata, &meta) != nil || meta.Funding != session.BYOKFunded {
			return true
		}
	}
	return false
}

// admissionPlan is the owner's plan for a billed admission, or nil when none
// applies. The edge may pass the plan from its last fenced read before
// admission instead of a second read.
func (s *Store) admissionPlan(ctx context.Context, a queue.Admitting, chunks []session.Chunk, details session.UploadDetails) (plan *AudioPlan, err error) {
	switch p := details.Plan; {
	case s.Plans == nil:
	case p != nil:
		plan = &AudioPlan{Plan: p.Plan, PaidUntil: p.PaidUntil, NewFree: p.NewFree, Now: p.Now}
	case details.ContentID != "" || requiresPlan(chunks):
		var observation AudioPlan
		observation, err = s.Plans.read(ctx, a)
		plan = &observation
	}
	if err != nil {
		return nil, err
	}
	return plan, nil
}

func validateUpload(a queue.Admitting, handle string, chunks []session.Chunk, details session.UploadDetails) (session.Kind, error) {
	kind, known := details.Kind.Normalize()
	if handle == "" || len(chunks) == 0 || len(chunks) > 128 || details.Files < 1 ||
		(details.Lane != "fresh" && details.Lane != "backfill") || !known {
		return "", session.ErrStoreEnvelope
	}
	if !details.ValidManifest() {
		return "", session.ErrStoreManifest
	}
	if err := validateRecord(kind, details, chunks); err != nil {
		return "", err
	}
	for _, c := range chunks {
		if err := validateChunk(a, c); err != nil {
			return "", err
		}
	}
	return kind, nil
}

// AdmitUpload records the upload and its chunks in one owner-scoped transaction.
func (s *Store) AdmitUpload(ctx context.Context, a queue.Admitting, handle string, chunks []session.Chunk, details session.UploadDetails) ([]session.Chunk, bool, error) {
	if err := a.Err(); err != nil {
		return nil, false, err
	}
	kind, validationErr := validateUpload(a, handle, chunks, details)
	if validationErr != nil {
		return nil, false, validationErr
	}
	details.Kind = kind
	var out admittedUpload
	plan, planErr := s.admissionPlan(ctx, a, chunks, details)
	if planErr != nil {
		return nil, false, planErr
	}
	uid := a.Tenant()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var err error
		out, err = s.recordUpload(ctx, tx, uid, handle, chunks, details, plan)
		if err == nil {
			err = s.fence(ctx, tx, handle, details.AcceptBy)
		}
		return err
	})
	if err == nil && out.silent > 0 && kind == session.ExternalUpload && s.ReceiptCandidates != nil {
		s.ReceiptCandidates(ctx, uid, []string{handle})
	}
	if err == nil && out.silent > 0 && s.ObserveCompleted != nil {
		s.ObserveCompleted("silent", out.silent)
	}
	s.observeAdmissions(out.routes, err)
	return out.chunks, out.inserted && err == nil, err
}

// acceptBy is the admission's last statement before commit: the database's own
// clock must still be before the deadline, or the whole admission, including
// its queued downstream work, rolls back. Only the commit itself follows it.
// fence refuses an admission past its acceptance deadline. AfterFence runs only
// for an admission that passed it, still inside the transaction.
func (s *Store) fence(ctx context.Context, tx pgx.Tx, handle string, deadline time.Time) error {
	if deadline.IsZero() {
		return nil
	}
	if err := acceptBy(ctx, tx, deadline); err != nil {
		return err
	}
	if s.AfterFence != nil {
		s.AfterFence(ctx, handle)
	}
	return nil
}

func acceptBy(ctx context.Context, tx pgx.Tx, deadline time.Time) error {
	var open bool
	if err := tx.QueryRow(ctx, "SELECT clock_timestamp() < $1", deadline).Scan(&open); err != nil {
		return err
	}
	if !open {
		return session.ErrExpired
	}
	return nil
}

// validateRecord checks the record evidence of an admission. An external upload
// carries none. A record kind's chunks must each lie inside one sealed range,
// and a Finish must name the seal of one of them.
func validateRecord(kind session.Kind, details session.UploadDetails, chunks []session.Chunk) error {
	if details.PartialContent != "" {
		if !validPage(kind, details, chunks) {
			return session.ErrRecordRanges
		}
		return nil
	}
	if kind == session.ExternalUpload {
		if len(details.RecordRanges) != 0 || details.Finish != nil {
			return session.ErrRecordExternal
		}
		return nil
	}
	if _, ok := rules.MergeRanges(nil, details.RecordRanges); !ok || len(details.RecordRanges) == 0 {
		return session.ErrRecordRanges
	}
	if f := details.Finish; f != nil && (kind != session.NativeRecord || !f.Valid() ||
		!slices.ContainsFunc(details.RecordRanges, func(r session.RecordRange) bool { return r.Revision == f.UploadRevision })) {
		return session.ErrRecordFinish
	}
	for _, c := range chunks {
		if len(details.RecordRanges) > 0 && !rules.Covered(details.RecordRanges, c.CaptureStart, c.CaptureEnd) {
			return session.ErrRecordCoverage
		}
	}
	return nil
}

type admittedUpload struct {
	chunks   []session.Chunk
	inserted bool
	silent   int
	routes   []session.Route
}

func (s *Store) recordUpload(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails, plan *AudioPlan) (admittedUpload, error) {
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
		return out, ErrEpochSealed
	}
	if details.ContentID != "" {
		var err error
		chunks, err = completeExternalManifest(ctx, tx, uid, handle, chunks, details)
		if err != nil || len(chunks) == 0 {
			return out, err
		}
	}
	if unfundedBackfill(plan, details.Lane, chunks) {
		return out, queue.ErrState
	}
	return insertUpload(ctx, tx, uid, handle, chunks, details, plan)
}

func insertUpload(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails, plan *AudioPlan) (admittedUpload, error) {
	var out admittedUpload
	var pending []string
	out.chunks = make([]session.Chunk, 0, len(chunks))
	for _, c := range chunks {
		row, fresh, err := admitChunk(ctx, tx, handle, c, details)
		if err != nil {
			return out, err
		}
		out.chunks = append(out.chunks, row)
		out.inserted = out.inserted || fresh
		if fresh && row.State == session.Pending {
			pending = append(pending, string(row.Key))
			out.routes = append(out.routes, row.Route)
		}
		if fresh && row.State == session.Silent {
			out.silent++
		}
	}
	if err := stampAdmission(ctx, tx, uid, pending, plan); err != nil {
		return out, err
	}
	// Page fills bind to the recording but never contribute a seal or Finish.
	if !hasRecordEvidence(details) {
		return out, nil
	}
	if err := applyRecordChunks(ctx, tx, uid, out.chunks, details); err != nil {
		return out, err
	}
	return out, nil
}

// applyRecordChunks applies record evidence once per session across every bound chunk.
func applyRecordChunks(ctx context.Context, tx pgx.Tx, uid string, chunks []session.Chunk, details session.UploadDetails) error {
	var applied []string
	for _, c := range chunks {
		if c.SessionID == "" || slices.Contains(applied, c.SessionID) {
			continue
		}
		applied = append(applied, c.SessionID)
		if err := applyRecord(ctx, tx, uid, c.SessionID, details); err != nil {
			return err
		}
	}
	if len(applied) == 0 {
		return session.ErrRecordUnbound
	}
	return nil
}

// applyRecord merges sealed ranges into the session and orders its Finish.
// A replacement Finish clears the published promotion of the one it replaces.
func applyRecord(ctx context.Context, tx pgx.Tx, uid, id string, details session.UploadDetails) error {
	var rawRanges, rawFinish []byte
	var deleted bool
	err := tx.QueryRow(ctx, `SELECT record_ranges,finish,deleted_at IS NOT NULL FROM sessions
		WHERE uid=$1 AND session_id=$2 FOR NO KEY UPDATE`, uid, id).Scan(&rawRanges, &rawFinish, &deleted)
	if err != nil || deleted {
		return err
	}
	var ranges []session.RecordRange
	var current *session.Finish
	if json.Unmarshal(rawRanges, &ranges) != nil || (rawFinish != nil && json.Unmarshal(rawFinish, &current) != nil) {
		return session.ErrRecordDecode
	}
	merged, ok := rules.MergeRanges(ranges, details.RecordRanges)
	if !ok {
		return session.ErrRangeMerge
	}
	rangesChanged := !slices.Equal(merged, ranges)
	next, replace := current, false
	if details.Finish != nil {
		switch session.AcceptFinish(current, *details.Finish) {
		case session.FinishReplace:
			next, replace = details.Finish, true
		case session.FinishConflict:
			return session.ErrFinishConflict
		case session.FinishKeep:
		}
	}
	if next != nil && ((rangesChanged && !replace) ||
		slices.ContainsFunc(merged, func(r session.RecordRange) bool { return r.Revision > next.UploadRevision })) {
		next, replace = nil, true
	}
	if !rangesChanged && !replace {
		return nil
	}
	encodedRanges, err := json.Marshal(append([]session.RecordRange{}, merged...))
	if err != nil {
		return err
	}
	var encodedFinish []byte
	if next != nil {
		if encodedFinish, err = json.Marshal(next); err != nil {
			return err
		}
	}
	_, err = tx.Exec(ctx, `UPDATE sessions SET record_ranges=$3::jsonb,finish=$4::jsonb,
		finished_at=CASE WHEN $5 THEN NULL ELSE finished_at END WHERE uid=$1 AND session_id=$2`,
		uid, id, string(encodedRanges), nullable(encodedFinish), replace)
	return err
}

func nullable(raw []byte) *string {
	if raw == nil {
		return nil
	}
	value := string(raw)
	return &value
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
	case err == nil && out.Kind != details.Kind:
		return session.Chunk{}, false, session.ErrChunkKind
	case err == nil:
		_, writeErr := tx.Exec(ctx, `UPDATE session_chunks SET upload_ids=array_append(upload_ids,$3),
 upload_details=upload_details||jsonb_build_object($3::text,jsonb_build_array($4::int,$5::text))
			WHERE uid=$1 AND chunk_key=$2 AND NOT upload_ids @> ARRAY[$3::text]`, c.UID, c.Key, handle, details.Files, details.Lane)
		return out, false, writeErr
	case !errors.Is(err, session.ErrAbsent):
		return session.Chunk{}, false, err
	}
	if c.State != session.Pending && c.State != session.Silent {
		return session.Chunk{}, false, session.ErrChunkState
	}
	c.SessionID = ""
	if c.State == session.Pending {
		if bindErr := bindSession(ctx, tx, &c, details.Kind); bindErr != nil {
			return session.Chunk{}, false, bindErr
		}
	}
	err = tx.QueryRow(ctx, `INSERT INTO session_chunks AS c
		(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,metadata,upload_ids,upload_details,kind)
		VALUES ($1,$2,NULLIF($3,''),$4,$5,$6,NULLIF($7,''),NULLIF($8,''),NULLIF($9::bigint,0),
        CASE WHEN $10::jsonb ? 'journal_generation' THEN $10::jsonb || jsonb_build_object('journal_content',$15::text)
             ELSE $10::jsonb END,ARRAY[$11::text],jsonb_build_object($11::text,jsonb_build_array($12::int,$13::text)),$14)
		RETURNING `+chunkColumns, c.UID, c.Key, c.SessionID, c.CaptureStart, c.CaptureEnd,
		c.State, c.Route, c.Object.URI, c.Object.Generation, c.Metadata, handle, details.Files, details.Lane, details.Kind, details.ContentID).Scan(chunkFields(&out)...)
	return out, err == nil, err
}

type sessionCandidate struct {
	rules.CaptureRange
	Kind session.Kind
}

// bindSession picks the chunk's session. Capture-gap binding joins only
// sessions of the chunk's kind. A native recording must name its recording
// conversation, and a conversation is owned by sessions of one kind.
func bindSession(ctx context.Context, tx pgx.Tx, c *session.Chunk, kind session.Kind) error {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return session.ErrBindMetadata
	}
	target := meta.ConversationID
	if meta.UntrustedCapture {
		target = ""
	}
	if kind == session.NativeRecord && target == "" {
		return session.ErrBindTarget
	}
	gap := session.CaptureGap.Seconds()
	rows, err := tx.Query(ctx, `SELECT session_id,capture_start_s,capture_end_s,kind FROM sessions
		WHERE uid=$1 AND empty_at IS NULL AND journal_generation IS NOT DISTINCT FROM $6::bigint AND
        (($4<>'' AND (target_conversation_id=$4 OR conversation_id=$4))
         OR ($4='' AND kind=$5 AND target_conversation_id='' AND capture_start_s<=$2 AND capture_end_s>=$3))
        ORDER BY (conversation_id=$4) DESC NULLS LAST, session_id`,
		c.UID, c.CaptureEnd+gap, c.CaptureStart-gap, target, kind, meta.JournalGeneration)
	if err != nil {
		return err
	}
	found, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (sessionCandidate, error) {
		var out sessionCandidate
		return out, row.Scan(&out.ID, &out.Start, &out.End, &out.Kind)
	})
	if err != nil {
		return err
	}
	candidates := make([]rules.CaptureRange, len(found))
	for i, f := range found {
		candidates[i] = f.CaptureRange
	}
	id := rules.SelectSession(c.CaptureStart, c.CaptureEnd, gap, candidates)
	if target != "" && len(found) > 0 {
		if found[0].Kind != kind {
			return session.ErrBindKind
		}
		id = found[0].ID
	}
	if id == "" {
		id = "bss_" + string(c.Key)
	}
	c.SessionID = id
	// Keep matching deleted intervals as tombstones. A late upload cannot create
	// another conversation for this session.
	var deleted bool
	err = tx.QueryRow(ctx, `INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,target_conversation_id,kind,journal_generation)
		VALUES ($1,$2,$3,$4,$5,$6,$7)
		ON CONFLICT (uid,session_id) DO UPDATE SET
		  capture_start_s=LEAST(sessions.capture_start_s,excluded.capture_start_s),
		  capture_end_s=GREATEST(sessions.capture_end_s,excluded.capture_end_s),
		  last_chunk_at=clock_timestamp()
		RETURNING deleted_at IS NOT NULL`, c.UID, id, c.CaptureStart, c.CaptureEnd, target, kind, meta.JournalGeneration).Scan(&deleted)
	if err == nil && deleted {
		return session.ErrDeleted
	}
	return err
}

func validPage(kind session.Kind, details session.UploadDetails, chunks []session.Chunk) bool {
	if kind != session.NativeRecord || !ValidKey(session.IdempotencyKey(details.PartialContent)) || len(details.RecordRanges) != 0 || details.Finish != nil {
		return false
	}
	for _, c := range chunks {
		var meta session.Metadata
		if json.Unmarshal(c.Metadata, &meta) != nil || meta.PartialContent != details.PartialContent {
			return false
		}
	}
	return true
}

func hasRecordEvidence(d session.UploadDetails) bool {
	return d.Kind != session.ExternalUpload && d.PartialContent == ""
}
