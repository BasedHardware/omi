package sessionstore

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const recordOwner = "record-owner"

func recordChunk(start float64, clip, target string) session.Chunk {
	meta, err := json.Marshal(session.Metadata{ConversationID: target})
	if err != nil {
		panic(err)
	}
	return session.Chunk{UID: recordOwner, Key: session.Key(recordOwner, start, sha256.Sum256([]byte(clip))),
		CaptureStart: start, CaptureEnd: start + 1, State: session.Pending, Route: session.GPU, Metadata: meta,
		Object: session.ObjectRef{URI: "gs://test/" + clip, Generation: 1}}
}

func admitRecord(t *testing.T, s *Store, q *queue.Store, details session.UploadDetails, chunks ...session.Chunk) ([]session.Chunk, error) {
	t.Helper()
	// These SQL-only fixtures have no Firestore. Seed their known open targets.
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES ('record-owner') ON CONFLICT DO NOTHING;
 INSERT INTO session_record_retention(uid,conversation_id,blocked)
 SELECT 'record-owner',cid,false FROM unnest(ARRAY['recording','finished-recording','open-recording']) cid ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	var rows []session.Chunk
	err := q.Tenant(t.Context(), recordOwner, func(sc *queue.Scope) error {
		var err error
		rows, _, err = s.AdmitUpload(t.Context(), sc.Admitting(), chunks[0].Key.UploadID(), chunks, details)
		return err
	})
	return rows, err
}

func readRecordSession(t *testing.T, s *Store, id string) session.Session {
	t.Helper()
	row, _, err := readSession(t.Context(), s.pool, recordOwner, id, false)
	if err != nil {
		t.Fatal(err)
	}
	return row
}

func TestRecordKindsKeepTheirOwnSessionsAndEvidence(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ranges := []session.RecordRange{{Start: 100, End: 400, Revision: 1}}
	native := session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord, RecordRanges: ranges}

	external, err := admitRecord(t, s, q, session.UploadDetails{Files: 1, Lane: "fresh"}, recordChunk(100, "sync", ""))
	if err != nil || external[0].Kind != session.ExternalUpload {
		t.Fatalf("external: %+v %v", external, err)
	}
	if got := readRecordSession(t, s, external[0].SessionID); got.Kind != session.ExternalUpload ||
		len(got.RecordRanges) != 0 || got.Finish != nil {
		t.Fatalf("an external session carries no record evidence: %+v", got)
	}
	wal, err := admitRecord(t, s, q, session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.WAL,
		RecordRanges: ranges}, recordChunk(101, "wal", ""))
	if err != nil || wal[0].Kind != session.WAL || wal[0].SessionID == external[0].SessionID {
		t.Fatalf("a WAL chunk inside the capture gap must not join an external session: %+v %v", wal, err)
	}
	rows, err := admitRecord(t, s, q, native, recordChunk(102, "rec", "recording"))
	if err != nil || rows[0].Kind != session.NativeRecord {
		t.Fatalf("native: %+v %v", rows, err)
	}
	got := readRecordSession(t, s, rows[0].SessionID)
	if got.Kind != session.NativeRecord || !slices.Equal(got.RecordRanges, ranges) {
		t.Fatalf("native session: %+v", got)
	}

	refused := map[string]struct {
		details session.UploadDetails
		chunk   session.Chunk
		detail  string
	}{
		"unknown kind":           {session.UploadDetails{Files: 1, Lane: "fresh", Kind: "phone"}, recordChunk(103, "a", ""), "store_envelope"},
		"external with ranges":   {session.UploadDetails{Files: 1, Lane: "fresh", RecordRanges: ranges}, recordChunk(103, "b", ""), "record_external"},
		"native without ranges":  {session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord}, recordChunk(103, "c", "recording"), "record_ranges"},
		"WAL without ranges":     {session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.WAL}, recordChunk(103, "c2", ""), "record_ranges"},
		"native all silent":      {native, session.Chunk{UID: recordOwner, Key: session.Key(recordOwner, 103, sha256.Sum256([]byte("silent"))), CaptureStart: 103, CaptureEnd: 104, State: session.Silent}, "record_unbound"},
		"native without target":  {native, recordChunk(103, "d", ""), "bind_target"},
		"outside the seal":       {native, recordChunk(500, "e", "recording"), "record_coverage"},
		"WAL with a Finish":      {session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.WAL, RecordRanges: ranges, Finish: &session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: 9}}, recordChunk(103, "f", ""), "record_finish"},
		"Finish of another seal": {session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord, RecordRanges: ranges, Finish: &session.Finish{JobID: "job", Revision: 1, UploadRevision: 2, SealedAt: 9}}, recordChunk(103, "g", "recording"), "record_finish"},
		"replay as another kind": {native, recordChunk(101, "wal", "recording"), "chunk_kind"},
		"target of another kind": {session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.WAL, RecordRanges: ranges}, recordChunk(103, "h", "recording"), "bind_kind"},
	}
	for name, c := range refused {
		_, err := admitRecord(t, s, q, c.details, c.chunk)
		if !errors.Is(err, session.ErrInvalid) || session.AdmissionDetail(err) != c.detail {
			t.Errorf("%s: %v, detail %q, want %q", name, err, session.AdmissionDetail(err), c.detail)
		}
	}
}

func TestNativeFinishIsOrderedAndPromotionIsRecordedOnce(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ranges := []session.RecordRange{{Start: 100, End: 400, Revision: 1}}
	chunk := recordChunk(100, "rec", "recording")
	details := func(finish *session.Finish, extra ...session.RecordRange) session.UploadDetails {
		return session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord,
			RecordRanges: append(slices.Clone(ranges), extra...), Finish: finish}
	}
	rows, err := admitRecord(t, s, q, details(nil), chunk)
	if err != nil {
		t.Fatal(err)
	}
	id := rows[0].SessionID
	first := session.Finish{JobID: "job", Revision: 3, UploadRevision: 1, SealedAt: 1764000000}
	// The Finish arrives with a replay of chunks admitted before it.
	if _, err := admitRecord(t, s, q, details(&first), chunk); err != nil {
		t.Fatal(err)
	}
	if got := readRecordSession(t, s, id); got.Finish == nil || *got.Finish != first || !got.FinishedAt.IsZero() {
		t.Fatalf("finish: %+v", got)
	}
	mark := func(f session.Finish) bool {
		var marked bool
		if err := q.Tenant(t.Context(), recordOwner, func(sc *queue.Scope) error {
			var err error
			marked, err = s.RecordFinished(t.Context(), sc.Admitting(), id, f)
			return err
		}); err != nil {
			t.Fatal(err)
		}
		return marked
	}
	if !mark(first) || mark(first) || readRecordSession(t, s, id).FinishedAt.IsZero() {
		t.Fatal("a promotion is recorded exactly once")
	}
	stale := first
	stale.Revision = 2
	if _, err := admitRecord(t, s, q, details(&stale), chunk); err != nil {
		t.Fatal(err)
	}
	if got := readRecordSession(t, s, id); *got.Finish != first || got.FinishedAt.IsZero() {
		t.Fatal("an older Finish must not replace a published one")
	}
	conflict := first
	conflict.JobID = "other"
	if _, err := admitRecord(t, s, q, details(&conflict), chunk); !errors.Is(err, session.ErrFinishConflict) {
		t.Fatalf("conflicting Finish: %v", err)
	}
	resealed := first
	resealed.UploadRevision, resealed.SealedAt = 2, first.SealedAt+60
	resumed := session.RecordRange{Start: 100, End: 460, Revision: 2}
	if _, err := admitRecord(t, s, q, details(&resealed, resumed), chunk); err != nil {
		t.Fatal(err)
	}
	got := readRecordSession(t, s, id)
	if *got.Finish != resealed || !got.FinishedAt.IsZero() || len(got.RecordRanges) != 2 {
		t.Fatalf("a reseal replaces the Finish and reopens promotion: %+v", got)
	}
	if mark(first) || !mark(resealed) {
		t.Fatal("only the current Finish can be marked")
	}
	// F3: Adding a newer range without its replacement Finish invalidates the
	// old Finish and promotion so the resumed recording cannot summarize early.
	resumedAgain := session.RecordRange{Start: 460, End: 520, Revision: 3}
	if _, err := admitRecord(t, s, q, details(nil, resumed, resumedAgain), recordChunk(470, "rec-rev3", "recording")); err != nil {
		t.Fatal(err)
	}
	got = readRecordSession(t, s, id)
	if got.Finish != nil || !got.FinishedAt.IsZero() || len(got.RecordRanges) != 3 {
		t.Fatalf("newer range without Finish must invalidate stale promotion: %+v", got)
	}
}

func TestFinishedRecordingPublishesAndSummarizesWithoutIdle(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ranges := []session.RecordRange{{Start: 100, End: 400, Revision: 1}}
	finish := session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: 1764000000}
	finished, err := admitRecord(t, s, q, session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord,
		RecordRanges: ranges, Finish: &finish}, recordChunk(100, "finished", "finished-recording"))
	if err != nil {
		t.Fatal(err)
	}
	open, err := admitRecord(t, s, q, session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord,
		RecordRanges: ranges}, recordChunk(100, "open", "open-recording"))
	if err != nil {
		t.Fatal(err)
	}
	// Both sessions published once and now hold one fresh, settled result.
	if _, err = s.pool.Exec(t.Context(), `UPDATE session_chunks SET state='complete',result='{}' WHERE uid=$1`, recordOwner); err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(t.Context(), `UPDATE sessions SET conversation_id=target_conversation_id,
		revision=2,flushed=1,dirty_since=clock_timestamp(),last_result_at=clock_timestamp() WHERE uid=$1`, recordOwner); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	if row := readRecordSession(t, s, finished[0].SessionID); !row.Drained || !publishDue(now, row) {
		t.Fatalf("drained finished session must be due: %+v", row)
	}
	if row := readRecordSession(t, s, open[0].SessionID); !row.Drained || publishDue(now, row) {
		t.Fatalf("an unfinished session waits for quiet: %+v", row)
	}
	if _, err := s.pool.Exec(t.Context(), `UPDATE sessions SET flushed=revision,dirty_since=NULL WHERE uid=$1`, recordOwner); err != nil {
		t.Fatal(err)
	}
	summaries := func() []SummaryTarget {
		out, err := s.SummaryTargets(t.Context(), time.Now(), 10)
		if err != nil {
			t.Fatal(err)
		}
		return out
	}
	if got := summaries(); len(got) != 0 {
		t.Fatalf("an unpromoted Finish waits for the idle window: %+v", got)
	}
	if err := q.Tenant(t.Context(), recordOwner, func(sc *queue.Scope) error {
		_, err := s.RecordFinished(t.Context(), sc.Admitting(), finished[0].SessionID, finish)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if got := summaries(); len(got) != 1 || got[0].ID != finished[0].SessionID {
		t.Fatalf("a promoted Finish summarizes at once: %+v", got)
	}
}

func TestExternalPartsCannotAcquireRecordEvidence(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	first, last := recordChunk(100, "first", ""), recordChunk(200, "last", "")
	details := session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, ContentID: string(first.Key),
		Keys: []session.IdempotencyKey{first.Key, last.Key}}
	appendPart := func(c session.Chunk, d session.UploadDetails) ([]session.Chunk, error) {
		var rows []session.Chunk
		err := q.Tenant(t.Context(), recordOwner, func(sc *queue.Scope) error {
			var err error
			rows, _, err = s.AdmitUpload(t.Context(), sc.Admitting(), first.Key.UploadID(), []session.Chunk{c}, d)
			return err
		})
		return rows, err
	}
	if rows, err := appendPart(first, details); err != nil || len(rows) != 0 {
		t.Fatalf("stage first part: %+v %v", rows, err)
	}
	for name, ranges := range map[string][]session.RecordRange{
		"mixed kind":              {{Start: 100, End: 201, Revision: 1}},
		"missing ranges":          nil,
		"only final part covered": {{Start: 200, End: 201, Revision: 1}},
	} {
		conflict := details
		conflict.Kind, conflict.RecordRanges = session.WAL, ranges
		if _, err := appendPart(last, conflict); !errors.Is(err, session.ErrInvalid) {
			t.Fatalf("%s: %v", name, err)
		}
	}
	rows, err := appendPart(last, details)
	if err != nil || len(rows) != 2 || rows[0].Kind != session.ExternalUpload || rows[1].Kind != session.ExternalUpload {
		t.Fatalf("external retry lost original custody: %+v %v", rows, err)
	}
}

func TestNativeRecordStatusReportsSettledSpeechSeconds(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	spoken := recordChunk(100, "spoken", "recording")
	byok := recordChunk(110, "byok", "recording")
	byok.Metadata = json.RawMessage(`{"engine_epoch":1,"conversation_id":"recording","funding":"byok"}`)
	details := session.UploadDetails{
		Files: 2, Lane: "fresh", EngineEpoch: 1, Kind: session.NativeRecord,
		RecordRanges: []session.RecordRange{{Start: 100, End: 120, Revision: 1}},
	}
	handle := spoken.Key.UploadID()
	if err := q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
		_, _, err := s.AdmitUpload(ctx, sc.Admitting(), handle, []session.Chunk{spoken, byok}, details)
		return err
	}); !errors.Is(err, queue.ErrState) {
		t.Fatalf("native admission without a retention row or document store: %v", err)
	}
	if _, err := admitRecord(t, s, q, details, spoken, byok); err != nil {
		t.Fatalf("admit: %v", err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete', speech_seconds=CASE WHEN chunk_key=$2 THEN 12.5 ELSE 9.0 END, result='{"words":[]}'::jsonb WHERE uid=$1`, recordOwner, spoken.Key); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE sessions SET conversation_id='recording', flushed=revision WHERE uid=$1`, recordOwner); err != nil {
		t.Fatal(err)
	}
	var st UploadStatus
	if err := q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
		var err error
		st, err = s.Status(ctx, sc.Admitting(), handle)
		return err
	}); err != nil {
		t.Fatalf("status: %v", err)
	}
	if st.Status != "completed" || st.SpeechSeconds == nil || *st.SpeechSeconds != 12.5 {
		t.Fatalf("expected completed with 12.5 non-BYOK speech seconds, got %+v", st)
	}
}

func TestRetainedFailureNeverPublishesSiblings(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	first, last := recordChunk(100, "first", "recording"), recordChunk(110, "last", "recording")
	first.Metadata = json.RawMessage(`{"conversation_id":"recording","retained_record":true}`)
	last.Metadata = first.Metadata
	d := session.UploadDetails{Files: 2, Lane: "fresh", EngineEpoch: 1, Kind: session.NativeRecord, RecordRanges: []session.RecordRange{{Start: 100, End: 101, Revision: 1}, {Start: 110, End: 111, Revision: 1}}}
	rows, err := admitRecord(t, s, q, d, first, last)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET revision=1,dirty_since=clock_timestamp(),last_result_at=clock_timestamp() WHERE uid=$1`, recordOwner); err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(ctx, `UPDATE session_chunks SET state='complete',result='{"words":[]}'::jsonb,result_revision=1 WHERE uid=$1 AND chunk_key=$2`, recordOwner, first.Key); err != nil {
		t.Fatal(err)
	}
	for _, state := range []string{"pending", "failed", "complete"} {
		if _, err = s.pool.Exec(ctx, `UPDATE session_chunks SET state=$3,result_revision=CASE WHEN $3='complete' THEN 1 ELSE NULL END WHERE uid=$1 AND chunk_key=$2`, recordOwner, last.Key, state); err != nil {
			t.Fatal(err)
		}
		row := readRecordSession(t, s, rows[0].SessionID)
		if publishDue(row.LastResultAt.Add(time.Hour), row) != (state == "complete") {
			t.Fatal(state, row.IncompleteRecord)
		}
		if state == "failed" {
			err = q.Tenant(ctx, recordOwner, func(sc *queue.Scope) error {
				status, e := s.Status(ctx, sc.Admitting(), first.Key.UploadID())
				if e == nil && status.Status != "failed" {
					t.Fatal(status)
				}
				return e
			})
			if err != nil {
				t.Fatal(err)
			}
		}
	}
}
