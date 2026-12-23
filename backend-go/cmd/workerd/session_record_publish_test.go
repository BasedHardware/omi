package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// recordFixture is a native recording admitted through the edge, settled by
// the GPU plane and published by the session runtime against the emulator.
type recordFixture struct {
	recordBench
	traceR, traceW *atomic.Int64
	operation      time.Time
	runtime        *sessionRuntime
	db             docstoretest.Bench
	ops            map[string]int
	codec          crypt.Codec
	uid            string
	sid            string
	audio          []byte
	ranges         []session.RecordRange
	finish         session.Finish
}

func openRecordFixture(t *testing.T, storedBytes func(string, rules.AssignmentRow, rules.AssignmentWrite) int) *recordFixture {
	t.Helper()
	var r, w atomic.Int64
	db := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { r.Add(int64(n)) },
		Write:   func(_, _, _ string) { w.Add(1) },
	})
	f := &recordFixture{traceR: &r, traceW: &w, recordBench: openRecordBench(t, true), db: db, ops: map[string]int{}, uid: "record-owner",
		codec: crypt.New("0123456789abcdef0123456789abcdef"), audio: speechSessionWAV(6),
		ranges: []session.RecordRange{{Start: recordCapture, End: recordCapture + 60, Revision: 1}},
		finish: session.Finish{JobID: "job", Revision: 1, UploadRevision: 1, SealedAt: recordCapture + 60}}
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(f.uid)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	start := time.Unix(recordCapture, 0).UTC()
	if _, err := user.Collection("conversations").Doc("recording").Set(ctx, map[string]any{
		"id": "recording", "status": "completed", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": start.Add(6 * time.Second), "source": "omi",
		"sync_content_revision": int64(3), "client_processing": map[string]any{"state": "stale"},
		"transcript_segments": []any{map[string]any{"id": "provisional", "text": "provisional", "start": 1.5, "end": 4.5,
			"speaker": "SPEAKER_00", "speaker_id": int64(4), "is_user": false, "person_id": nil}},
	}); err != nil {
		t.Fatal(err)
	}
	count := func(path, op string, n int) { f.ops[path+"/"+op] += n }
	writer := batchconv.SessionWriter{Docs: db.Store, Codec: f.codec, Clock: clock.Fixed{T: start.Add(time.Hour)}, Count: count}
	f.privacy.DiscardProvisional = writer.ProvisionalCleanup(f.queue)
	f.store.NativeDocs = db.Store
	f.runtime = &sessionRuntime{store: f.store, privacy: f.privacy, writer: writer, nativeRecord: true,
		gpu:     sessionGPU{queue: f.queue, store: f.store},
		records: &recordPublisher{writer: batchconv.RecordWriter{SessionWriter: writer, StoredBytes: storedBytes}}}
	return f
}

func (f *recordFixture) admit(record sessionRecordWire) int {
	f.t.Helper()
	return f.post(f.uid, recordAdmission(f.audio, record))
}

// settle claims and settles every pending chunk with the batch words.
func (f *recordFixture) settle() {
	f.t.Helper()
	ctx := f.t.Context()
	leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) == 0 {
		f.t.Fatalf("claim: %+v %v", leases, err)
	}
	raw, err := json.Marshal(map[string]any{
		"audio_seconds": 6, "speech_seconds": 3.5,
		"words":       []map[string]any{{"word": "Batch words.", "timestamp": []float64{1.25, 4.75}}},
		"diarization": map[string]any{"turns": []map[string]any{{"start": 1, "end": 5, "speaker": "SPEAKER_02"}}},
	})
	if err != nil {
		f.t.Fatal(err)
	}
	f.scope(func(a queue.Admitting) error {
		for _, held := range leases {
			if granted, err := f.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation()); err != nil || !granted {
				f.t.Fatalf("grant: %v %v", granted, err)
			}
			if _, err := f.store.Settle(ctx, a, held.Chunk.Key, held.Reservation(), session.Result{Payload: raw, SpeechSeconds: 3.5, Paid: true}); err != nil {
				return err
			}
			f.sid = held.Chunk.SessionID
		}
		return nil
	})
}

func (f *recordFixture) scope(fn func(queue.Admitting) error) {
	f.t.Helper()
	if err := f.queue.Tenant(f.t.Context(), f.uid, func(sc *queue.Scope) error { return fn(sc.Admitting()) }); err != nil {
		f.t.Fatal(err)
	}
}

type recordState struct {
	revision, flushed int64
	dirty, finished   bool
	finish            []byte
}

func (f *recordFixture) state() recordState {
	f.t.Helper()
	var s recordState
	if err := f.pool.QueryRow(f.t.Context(), `SELECT revision,flushed,dirty_since IS NOT NULL,finished_at IS NOT NULL,finish
		FROM sessions WHERE uid=$1 AND session_id=$2`, f.uid, f.sid).Scan(&s.revision, &s.flushed, &s.dirty, &s.finished, &s.finish); err != nil {
		f.t.Fatal(err)
	}
	return s
}

func (f *recordFixture) recording() map[string]any {
	f.t.Helper()
	snap, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	return snap.Data()
}

func (f *recordFixture) transcript() []string {
	f.t.Helper()
	stored := f.recording()
	raw, err := json.Marshal(map[string]any{"base64": stored["transcript_segments"]})
	if err != nil {
		f.t.Fatal(err)
	}
	segments, err := f.codec.Decode(f.uid, crypt.Transcript{Segments: raw, Compressed: true})
	if err != nil {
		f.t.Fatal(err)
	}
	encoded, err := json.Marshal(segments)
	if err != nil {
		f.t.Fatal(err)
	}
	var rows []struct {
		Text string `json:"text"`
	}
	if err := json.Unmarshal(encoded, &rows); err != nil {
		f.t.Fatal(err)
	}
	texts := make([]string, len(rows))
	for i, row := range rows {
		texts[i] = row.Text
	}
	return texts
}

// rawTranscript is the stored transcript field exactly as written.
func (f *recordFixture) rawTranscript() string {
	f.t.Helper()
	raw, err := json.Marshal(f.recording()["transcript_segments"])
	if err != nil {
		f.t.Fatal(err)
	}
	return string(raw)
}

func (f *recordFixture) summaryDue() bool {
	f.t.Helper()
	targets, err := f.store.SummaryTargets(f.t.Context(), time.Now(), 10)
	if err != nil {
		f.t.Fatal(err)
	}
	for _, target := range targets {
		if target.UID == f.uid && target.ID == f.sid {
			return true
		}
	}
	return false
}

func TestNativeRecordPublishesWithoutDebounceAndPromotesOnce(t *testing.T) {
	f := openRecordFixture(t, nil)
	f.store.ReceiptCandidates = func(context.Context, string, []string) {
		t.Error("native recording woke phone upload waiters")
	}
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	if f.sid == "" || f.count(`SELECT count(*) FROM sessions WHERE kind='native_record' AND target_conversation_id='recording'`) != 1 {
		t.Fatal("the recording was not bound to its native session")
	}
	// The first pass binds the recording; the second replaces its text at
	// once although the result is younger than the ten-second debounce.
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.transcript(); len(got) != 1 || got[0] != "Batch words." {
		t.Fatalf("record transcript: %v", got)
	}
	stored := f.recording()
	if _, cleared := stored["client_processing"]; cleared || stored["sync_content_revision"] != int64(4) {
		t.Fatalf("record fields: %v", stored)
	}
	if f.ops["record/write"] != 1 || f.ops["flush/write"] != 0 || f.ops["initialize/write"] != 0 {
		t.Fatalf("a native recording writes only its replacement: %v", f.ops)
	}
	if state := f.state(); state.dirty || state.flushed != state.revision || state.finished {
		t.Fatalf("published but not yet promoted: %+v", state)
	}
	if f.summaryDue() {
		t.Fatal("an unpromoted recording summarized before the idle window")
	}
	for range 2 {
		if err := f.runtime.promote(ctx); err != nil {
			t.Fatal(err)
		}
	}
	var promotions int
	if err := f.pool.QueryRow(ctx, `SELECT count(DISTINCT finished_at) FROM sessions WHERE uid=$1 AND finished_at IS NOT NULL`, f.uid).Scan(&promotions); err != nil {
		t.Fatal(err)
	}
	if promotions != 1 || !f.state().finished || !f.summaryDue() {
		t.Fatalf("a finished, drained recording is promoted once and summarizes at once: %d", promotions)
	}
	// Publishing again is a no-op: nothing is dirty and the text is current.
	if err := f.runtime.publish(ctx); err != nil || f.ops["record/write"] != 1 {
		t.Fatalf("republish: %v %v", err, f.ops)
	}
}

func TestPL1054SealedNativeRecordWithEmptyPreviewKeepsBatchWork(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	ref := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording")
	recording := f.recording()
	recording["transcript_segments"] = []any{}
	recording["record_audio_closed"] = true
	if _, err := ref.Set(ctx, recording); err != nil {
		t.Fatal(err)
	}
	sealed := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}
	for range 2 {
		if code := f.admit(sealed); code != http.StatusOK {
			t.Fatalf("sealed native admission = %d", code)
		}
	}
	if owed := f.count(`SELECT count(*) FROM session_chunks WHERE kind='native_record' AND state='pending'`); owed != 1 {
		t.Fatalf("sealed audio owes exactly one native transcription after replay, got %d", owed)
	}
	staging, ok := f.edge.intake.Objects.(*memoryObjects)
	if !ok {
		t.Fatal("the native record fixture must provide inspectable staging")
	}
	if len(staging.objects) != 1 {
		t.Fatalf("sealed audio should have one staged copy after replay, got %d", len(staging.objects))
	}
	for _, staged := range staging.objects {
		if !bytes.Equal(staged, f.audio) {
			t.Fatal("staging changed the sealed recording bytes")
		}
	}
	before := f.recording()
	if preview, ok := before["transcript_segments"].([]any); !ok || len(preview) != 0 {
		t.Fatalf("the live preview must still be empty before batch settlement: %v", preview)
	}
	if before["record_audio_closed"] != true || before["discarded"] == true {
		t.Fatal("native admission changed the sealed recording's disposition")
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.transcript(); len(got) != 1 || got[0] != "Batch words." {
		t.Fatalf("batch transcript for the original recording = %v", got)
	}
}

func TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished {
		t.Fatalf("first promotion: %v", err)
	}
	// An older finalization revision, replayed with the same audio, is ignored.
	older := f.finish
	older.Revision = 0
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &older}); code != http.StatusUnprocessableEntity {
		t.Fatalf("an invalid older Finish = %d", code)
	}
	stale := f.finish
	f.finish.Revision = 2
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("newer Finish = %d", code)
	}
	if state := f.state(); state.finished {
		t.Fatal("a newer finalization revision must reopen promotion")
	}
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &stale}); code != http.StatusOK {
		t.Fatalf("older Finish replay = %d", code)
	}
	var current session.Finish
	if err := json.Unmarshal(f.state().finish, &current); err != nil || current != f.finish {
		t.Fatalf("an older Finish replaced the newer one: %+v %v", current, err)
	}
	f.scope(func(a queue.Admitting) error {
		if marked, err := f.store.PromoteFinished(ctx, a, f.sid, stale); err != nil || marked {
			t.Fatalf("a replaced Finish was promoted: %v %v", marked, err)
		}
		return nil
	})
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished {
		t.Fatalf("the newer Finish promotes: %v", err)
	}
	// A reseal of the same revision with a resumed range reopens promotion again.
	resealed := f.finish
	resealed.UploadRevision, resealed.SealedAt = 2, f.finish.SealedAt+60
	resumed := append(append([]session.RecordRange{}, f.ranges...), session.RecordRange{Start: recordCapture, End: recordCapture + 120, Revision: 2})
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: resumed, Finish: &resealed}); code != http.StatusOK {
		t.Fatalf("reseal = %d", code)
	}
	if f.state().finished {
		t.Fatal("a reseal must reopen promotion")
	}
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished {
		t.Fatalf("the reseal promotes: %v", err)
	}
}

func TestNativeRecordRolloverParksWithoutAnyWrite(t *testing.T) {
	oversized := func(string, rules.AssignmentRow, rules.AssignmentWrite) int { return 1 << 30 }
	f := openRecordFixture(t, oversized)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	before := f.rawTranscript()
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatal(err)
	}
	f.scope(func(a queue.Admitting) error {
		err := f.store.Publish(ctx, a, f.sid, time.Now(), f.runtime.records.writer)
		if !errors.Is(err, batchconv.ErrRecordRollover) {
			t.Fatalf("an oversized replacement = %v, want ErrRecordRollover", err)
		}
		return nil
	})
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatalf("a rollover is parked, not a pass failure: %v", err)
	}
	reads := f.ops["record/read"]
	if err := f.runtime.publish(ctx); err != nil || f.ops["record/read"] != reads {
		t.Fatalf("a parked session must not be retried every pass: %v %v", err, f.ops)
	}
	after, stored := f.rawTranscript(), f.recording()
	_, processing := stored["client_processing"]
	if before != after || !strings.Contains(after, `"provisional"`) || !processing || stored["sync_content_revision"] != int64(3) || f.ops["record/write"] != 0 {
		t.Fatalf("a rollover wrote to the recording: %v", f.ops)
	}
	if err := f.runtime.promote(ctx); err != nil {
		t.Fatal(err)
	}
	if state := f.state(); !state.dirty || state.flushed == state.revision || state.finished || f.summaryDue() {
		t.Fatalf("a rollover must leave the revision unpublished and unpromoted: %+v", state)
	}
}

func TestNativeRecordChunkWithLongPausePreservesAllSpeech(t *testing.T) {
	// F1: a native_record chunk whose speech spans a >=120 s pause (or >300 s
	// unit) must replace the whole chunk span in one ReplaceRecord transaction
	// so later speech never wipes earlier speech (matching projection.py:1090).
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	f.ranges = []session.RecordRange{{Start: recordCapture, End: recordCapture + 400, Revision: 1}}
	f.finish.SealedAt = recordCapture + 400
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	// Widen the admitted chunk's capture span to 360 s and settle two speech
	// runs separated by a 150 s pause (which SplitAssignmentMedia would split).
	if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET capture_end_s=$1 WHERE uid=$2`, float64(recordCapture+360), f.uid); err != nil {
		t.Fatal(err)
	}
	leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %+v %v", leases, err)
	}
	raw, err := json.Marshal(map[string]any{
		"audio_seconds": 360, "speech_seconds": 6.0,
		"words": []map[string]any{
			{"word": "First", "timestamp": []float64{1.0, 2.0}},
			{"word": "run.", "timestamp": []float64{2.1, 3.0}},
			{"word": "Second", "timestamp": []float64{160.0, 161.0}},
			{"word": "run.", "timestamp": []float64{161.1, 162.0}},
		},
		"diarization": map[string]any{"turns": []map[string]any{
			{"start": 1, "end": 3, "speaker": "SPEAKER_01"},
			{"start": 160, "end": 162, "speaker": "SPEAKER_02"},
		}},
	})
	if err != nil {
		t.Fatal(err)
	}
	f.scope(func(a queue.Admitting) error {
		if granted, authErr := f.store.Authorize(ctx, a, leases[0].Chunk.Key, leases[0].Reservation()); authErr != nil || !granted {
			t.Fatalf("grant: %v %v", granted, authErr)
		}
		if _, settleErr := f.store.Settle(ctx, a, leases[0].Chunk.Key, leases[0].Reservation(), session.Result{Payload: raw, SpeechSeconds: 6.0, Paid: true}); settleErr != nil {
			return settleErr
		}
		f.sid = leases[0].Chunk.SessionID
		return nil
	})
	for range 2 {
		if pubErr := f.runtime.publish(ctx); pubErr != nil {
			t.Fatal(pubErr)
		}
	}
	got := strings.Join(f.transcript(), " ")
	if !strings.Contains(got, "First run.") || !strings.Contains(got, "Second run.") {
		t.Fatalf("both speech runs must survive in one replacement: %q", got)
	}
	if f.ops["record/write"] != 1 {
		t.Fatalf("long native_record chunk wrote %d times, want 1", f.ops["record/write"])
	}
}

func TestNativeRecordSoftDeletedTargetRetiresSession(t *testing.T) {
	// F2: a recording soft-deleted/merged after session binding returns
	// record_target_retired, which must retire the session instead of retrying.
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	// First pass binds the live recording conversation.
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatal(err)
	}
	// Recording is then soft-deleted/merged before the flush pass runs.
	ref := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording")
	doc := f.recording()
	doc["deleted"] = true
	if _, err := ref.Set(ctx, doc); err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatalf("retired target publish = %v", err)
	}
	var deleted bool
	if err := f.pool.QueryRow(ctx, `SELECT deleted_at IS NOT NULL FROM sessions WHERE uid=$1 AND session_id=$2`, f.uid, f.sid).Scan(&deleted); err != nil {
		t.Fatal(err)
	}
	if !deleted {
		t.Fatalf("soft-deleted recording must retire the session: deleted=%t state=%+v", deleted, f.state())
	}
	reads := f.ops["record/read"]
	if err := f.runtime.publish(ctx); err != nil || f.ops["record/read"] != reads {
		t.Fatalf("retired session must not retry: %v %v", err, f.ops)
	}
}

func TestPartialRecordPreservesTextUntilAuthoritativeFinish(t *testing.T) {
	f := openRecordFixture(t, nil)
	before := f.rawTranscript()
	page := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord})
	page.Chunks[0].Meta.PartialContent = strings.Repeat("a", 64)
	if code := f.post(f.uid, page); code != http.StatusOK {
		t.Fatalf("page: %d", code)
	}
	f.settle()
	f.scope(func(a queue.Admitting) error {
		for range 2 {
			if err := f.store.Publish(t.Context(), a, f.sid, time.Now().Add(time.Minute), f.runtime.records.writer); err != nil {
				return err
			}
		}
		return nil
	})
	if got := f.rawTranscript(); got != before || f.state().dirty || len(f.state().finish) > 0 {
		t.Fatalf("partial: %v %+v", got, f.state())
	}
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	if err := f.runtime.publish(t.Context()); err != nil {
		t.Fatal(err)
	}
	if got := f.transcript(); len(got) != 1 || got[0] != "Batch words." || f.ops["record/write"] != 2 {
		t.Fatalf("reseal: %v %v", got, f.ops)
	}
}
