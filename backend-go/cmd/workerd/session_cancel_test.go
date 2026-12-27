package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type cancelReply struct {
	Version       int                        `json:"version"`
	Outcome       sessionstore.CancelOutcome `json:"outcome"`
	Erased        bool                       `json:"erased"`
	Conversations []string                   `json:"conversation_ids"`
}

func (r cancelReply) is(outcome sessionstore.CancelOutcome, erased bool, conversations ...string) bool {
	return r.Version == 1 && r.Outcome == outcome && r.Erased == erased && r.Conversations != nil && slices.Equal(r.Conversations, conversations)
}

func postCancel(t *testing.T, edge sessionHTTP, uid, handle string) cancelReply {
	t.Helper()
	response := httptest.NewRecorder()
	edge.cancel(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionCancelPath, strings.NewReader(`{"handle":"`+handle+`"}`)), uid)
	var reply cancelReply
	if err := json.Unmarshal(response.Body.Bytes(), &reply); err != nil || response.Code != http.StatusOK {
		t.Fatalf("cancel: %d %s", response.Code, response.Body)
	}
	return reply
}

func (f *recordFixture) cancel(handle string) cancelReply {
	f.t.Helper()
	return postCancel(f.t, f.edge, f.uid, handle)
}

func (f *recordFixture) exec(query string, args ...any) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), query, args...); err != nil {
		f.t.Fatal(err)
	}
}

func (f *recordFixture) poll(handle string) (out sessionstore.UploadStatus) {
	f.t.Helper()
	f.scope(func(a queue.Admitting) (err error) {
		out, err = f.store.Status(f.t.Context(), a, handle)
		return err
	})
	return out
}

func (f *recordFixture) stagedObjects() map[session.IdempotencyKey][]byte {
	f.t.Helper()
	staging, ok := f.edge.intake.Objects.(*memoryObjects)
	if !ok {
		f.t.Fatal("not the staging of the tests")
	}
	return staging.objects
}

func (f *recordFixture) staged() int { return len(f.stagedObjects()) }

// erase runs every due cleanup against the staged objects.
func (f *recordFixture) erase(begin func(context.Context, string) (bool, func(context.Context) error, error), fail error) {
	f.t.Helper()
	objects := f.stagedObjects()
	f.exec("UPDATE session_chunks SET staging_purge_at=now()-interval '1 second' WHERE staging_purge_at IS NOT NULL")
	for range 4 {
		if _, err := f.privacy.Purge(f.t.Context(), sessionprivacy.Eraser{Begin: begin, Remove: func(_ context.Context, uid, key string) error {
			if uid != f.uid || key == "" {
				f.t.Fatal("cleanup reached beyond the upload")
			}
			if fail == nil {
				delete(objects, session.IdempotencyKey(key))
			}
			return fail
		}}); err != nil && fail == nil {
			f.t.Fatal(err)
		}
	}
}

func (f *recordFixture) publishAll() {
	f.t.Helper()
	for range 4 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			f.t.Fatal(err)
		}
	}
}

func (f *recordFixture) card() bool { return f.db.Exists(f.t, "users/"+f.uid+"/conversations/"+f.sid) }

// newUpload admits one phone upload that no other recording matches.
func newUpload(t *testing.T) (*recordFixture, sessionAdmissionWire, string) {
	t.Helper()
	f, wire := closedUpload(t, false)
	f.store.SecondTranscriber = true
	wire.Chunks[0].Capture += 90000
	wire.Keys = uploadKeys(f.uid, wire)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM session_chunks").Scan(&f.sid); err != nil {
		t.Fatal(err)
	}
	return f, wire, session.UploadHandle(wire.Keys)
}

// send uploads the fixture's audio once for every start, in seconds after the first upload, as one upload.
func (f *recordFixture) send(wire sessionAdmissionWire, at ...float64) (code int, handle string) {
	f.t.Helper()
	first := wire.Chunks[0]
	wire.Files, wire.Chunks, wire.Keys = len(at), nil, nil
	for _, seconds := range at {
		chunk := first
		chunk.Capture += seconds
		wire.Chunks = append(wire.Chunks, chunk)
	}
	wire.Keys = uploadKeys(f.uid, wire)
	return f.post(f.uid, wire), session.UploadHandle(wire.Keys)
}

// disposition is what an upload is told that has no session of its own to name.
func (f *recordFixture) disposition(wire sessionAdmissionWire) string {
	f.t.Helper()
	body, err := json.Marshal(wire)
	if err != nil {
		f.t.Fatal(err)
	}
	response := httptest.NewRecorder()
	f.edge.admit(response, httptest.NewRequestWithContext(f.t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: f.uid})
	var reply struct {
		Disposition string `json:"disposition"`
	}
	if err = json.Unmarshal(response.Body.Bytes(), &reply); err != nil || response.Code != http.StatusOK {
		f.t.Fatalf("upload: %d %s", response.Code, response.Body)
	}
	return reply.Disposition
}

func (f *recordFixture) mustSend(wire sessionAdmissionWire, at ...float64) string {
	f.t.Helper()
	code, handle := f.send(wire, at...)
	if code != http.StatusOK {
		f.t.Fatalf("admit: %d", code)
	}
	return handle
}

// stopped counts the chunks that a request ended, and open those that wait for a worker untouched.
func (f *recordFixture) stopped() int {
	return f.count("SELECT count(*) FROM session_chunks WHERE metadata ? 'owner_cancelled'")
}

func (f *recordFixture) open() int {
	return f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND staging_purge_at IS NULL AND object_uri IS NOT NULL AND NOT metadata ? 'owner_cancelled'")
}

// take leases the chunk, as a worker does before it computes.
func (f *recordFixture) take(authorize bool) sessionstore.Lease {
	f.t.Helper()
	leases, err := f.store.Claim(f.t.Context(), session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("claim: %v %v", leases, err)
	}
	if authorize {
		f.scope(func(a queue.Admitting) error {
			granted, err := f.store.Authorize(f.t.Context(), a, leases[0].Chunk.Key, leases[0].Reservation())
			if !granted {
				f.t.Fatal("not authorized")
			}
			return err
		})
	}
	return leases[0]
}

// cancelFixtureResult is one line of a recording of six seconds.
const cancelFixtureResult = `{"audio_seconds":6,"speech_seconds":3.5,"words":[{"word":"Batch words.","timestamp":[1.25,4.75]}],
	"diarization":{"turns":[{"start":1,"end":5,"speaker":"SPEAKER_02"}]}}`

// late is a worker's answer that arrives after the owner's request.
func (f *recordFixture) late(held sessionstore.Lease) {
	f.t.Helper()
	f.scope(func(a queue.Admitting) error {
		_, err := f.store.Settle(f.t.Context(), a, held.Chunk.Key, held.Reservation(),
			session.Result{Payload: json.RawMessage(cancelFixtureResult), SpeechSeconds: 3.5, Paid: true})
		if err == nil {
			f.t.Log("late result dropped")
		}
		return nil
	})
}

// Whatever a worker had done with the audio before the request, nothing of it is published afterwards, and
// its staged copy goes.
func TestOwnerCancelStopsAnUploadWithoutPublishedText(t *testing.T) {
	for name, tc := range map[string]struct {
		before      func(*recordFixture) func()
		placeholder bool
	}{
		"waits":                        {before: func(*recordFixture) func() { return nil }},
		"waits behind its placeholder": {placeholder: true},
		"waits for allowance": {before: func(f *recordFixture) func() {
			f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '5 days',staging_purge_if_refused_at=now()+interval '6 days'")
			return nil
		}},
		"leased": {before: func(f *recordFixture) func() { held := f.take(false); return func() { f.late(held) } }},
		"sent":   {before: func(f *recordFixture) func() { held := f.take(true); return func() { f.late(held) } }},
		"sent behind its placeholder": {placeholder: true, before: func(f *recordFixture) func() {
			held := f.take(true)
			return func() { f.late(held) }
		}},
		"text is ready":                        {before: func(f *recordFixture) func() { f.settle(); return nil }},
		"text is ready behind its placeholder": {placeholder: true, before: func(f *recordFixture) func() { f.settle(); return nil }},
		"failed": {before: func(f *recordFixture) func() {
			f.exec("UPDATE session_chunks SET state='failed',settled_at=now(),attempts=3")
			return nil
		}},
		"hold expired": {before: func(f *recordFixture) func() {
			f.exec("UPDATE session_chunks SET state='failed',settled_at=now(),allowance_deadline=now()-interval '1 minute'")
			return nil
		}},
	} {
		t.Run(name, func(t *testing.T) {
			f, wire, handle := newUpload(t)
			if tc.placeholder {
				if err := f.publishExternal(f.runtime.writer); err != nil || !f.card() {
					t.Fatalf("no placeholder: %v", err)
				}
			}
			var late func()
			if tc.before != nil {
				late = tc.before(f)
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
				t.Fatalf("first request: %+v", got)
			}
			if late != nil {
				late()
			}
			f.publishAll()
			if f.card() {
				t.Fatal("the upload has a card")
			}
			if f.count("SELECT count(*) FROM session_chunks WHERE state='failed' AND result IS NULL AND result_revision IS NULL AND lease_until IS NULL") != 1 ||
				f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND conversation_id IS NULL AND dirty_since IS NULL") != 1 {
				t.Fatal("the upload can still publish")
			}
			if n, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute); err != nil || len(n) != 0 {
				t.Fatalf("claimed again: %v %v", n, err)
			}
			if got := f.poll(handle); got.Status != "failed" || got.Reason != "owner_cancelled" || got.Result != nil && len(got.Result.New)+len(got.Result.Updated) != 0 {
				t.Fatalf("poll: %+v", got)
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
				t.Fatalf("repeated request before the cleanup: %+v", got)
			}
			f.erase(noHold, nil)
			if f.staged() != 0 || f.count("SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL OR staging_purge_at IS NOT NULL") != 0 {
				t.Fatalf("%d staged copies are left", f.staged())
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, true) {
				t.Fatalf("repeated request after the cleanup: %+v", got)
			}
			// A copy of the same upload that was still on its way. The caller takes no other answer.
			if got := f.disposition(wire); got != "cache_hit" || f.staged() != 0 ||
				f.count("SELECT count(*) FROM session_chunks WHERE state='failed' AND object_uri IS NULL") != 1 {
				t.Fatalf("a late copy was taken: %q, %d staged", got, f.staged())
			}
		})
	}
}

func TestOwnerCancelLeavesPublishedText(t *testing.T) {
	f, _, handle := newUpload(t)
	f.settle()
	f.publishAll()
	const rows = "SELECT count(*) FROM session_chunks WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL AND staging_purge_at IS NULL AND metadata->'owner_cancelled' IS NULL"
	for range 2 {
		if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) {
			t.Fatalf("published: %+v", got)
		}
	}
	if !f.card() || f.count(rows) != 1 || f.staged() != 1 || f.state().flushed != 1 {
		t.Fatal("a published upload changed")
	}
}

// Another owner's upload answers exactly like one that never existed.
func TestOwnerCancelTellsNothingToAnotherOwner(t *testing.T) {
	f, wire, handle := newUpload(t)
	before := f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND metadata->'owner_cancelled' IS NULL AND staging_purge_at IS NULL")
	unknown := "bp_go_" + strings.Repeat("a", 64)
	if theirs, none := postCancel(t, f.edge, "stranger", handle), postCancel(t, f.edge, f.uid, unknown); !theirs.is(sessionstore.CancelAbsent, false) || !none.is(sessionstore.CancelAbsent, false) {
		t.Fatalf("stranger %+v, unknown %+v", theirs, none)
	}
	if before != 1 || f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND metadata->'owner_cancelled' IS NULL AND staging_purge_at IS NULL") != 1 {
		t.Fatal("another owner's request changed the upload")
	}
	f.cancel(handle)
	for uid, want := range map[string]bool{f.uid: true, "stranger": false} {
		if err := f.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			deleted, erasing, err := f.store.UploadFence(t.Context(), sc.Admitting(), handle, wire.Keys)
			if deleted != want || erasing != want {
				t.Errorf("fence of %q: deleted %t, erasing %t", uid, deleted, erasing)
			}
			return err
		}); err != nil {
			t.Fatal(err)
		}
	}
}

// A silent piece keeps its state, and nothing is left that a later pass would work on.
func TestOwnerCancelLeavesNoWorkBehind(t *testing.T) {
	for name, tc := range map[string]struct{ state, change string }{
		"silent":                          {"silent", `UPDATE session_chunks SET state='silent',session_id=NULL,settled_at=now()`},
		"failed":                          {"failed", `UPDATE session_chunks SET state='failed',settled_at=now(),metadata=metadata||'{"second_error_due":true,"vendor_job":"x","speech_due":true}'`},
		"a repeat that waits for nothing": {"failed", `UPDATE session_chunks SET state='failed',settled_at=now(),allowance_deadline=now(),metadata=metadata||'{"already_recorded":1}'`},
	} {
		t.Run(name, func(t *testing.T) {
			f, _, handle := newUpload(t)
			f.exec(tc.change)
			got := f.cancel(handle)
			if !got.is(sessionstore.CancelStopped, false) || f.stopped() != 1 || f.poll(handle).Reason != "owner_cancelled" ||
				f.count("SELECT count(*) FROM session_chunks WHERE state='"+tc.state+"' AND NOT metadata ?| ARRAY['second_error_due','vendor_job','speech_due']") != 1 {
				t.Fatalf("%d stopped, %+v: %+v", f.stopped(), f.poll(handle), got)
			}
		})
	}
}

func TestOwnerCancelRefusesABadRequest(t *testing.T) {
	f := newSessionAudioFixture(t)
	good := `{"handle":"bp_go_` + strings.Repeat("a", 64) + `"}`
	if code, _ := f.raw("owner", sessionCancelPath, good); code != http.StatusOK {
		t.Fatalf("signed request: %d", code)
	}
	for _, body := range []string{``, `{}`, `{"handle":"bp_go_"}`, `{"handle":"` + strings.Repeat("a", 64) + `"}`, strings.TrimSuffix(good, "}") + `,"uid":"other"}`, good + good} {
		if code, _ := f.raw("owner", sessionCancelPath, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("%q: %d", body, code)
		}
	}
	response := httptest.NewRecorder()
	f.mux.ServeHTTP(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionCancelPath, strings.NewReader(good)))
	if response.Code != http.StatusUnauthorized {
		t.Fatalf("no proof: %d", response.Code)
	}
}

// A request that could not be decided says so. The phone asks again.
func TestOwnerCancelDoesNotAnswerWhatItDoesNotKnow(t *testing.T) {
	f, _, handle := newUpload(t)
	gone, stop := context.WithCancel(t.Context())
	stop()
	response := httptest.NewRecorder()
	f.edge.cancel(response, httptest.NewRequestWithContext(gone, http.MethodPost, sessionCancelPath, strings.NewReader(`{"handle":"`+handle+`"}`)), f.uid)
	if response.Code != http.StatusServiceUnavailable || f.stopped() != 0 {
		t.Fatalf("%d %s", response.Code, response.Body)
	}
	f.settle()
	f.publishAll()
	f.store.NativeDocs = nil // Which conversation has the text cannot be read.
	response = httptest.NewRecorder()
	f.edge.cancel(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionCancelPath, strings.NewReader(`{"handle":"`+handle+`"}`)), f.uid)
	if response.Code != http.StatusServiceUnavailable {
		t.Fatalf("%d %s", response.Code, response.Body)
	}
}

func TestOwnerCancelLeavesAudioThatAnotherServerRecordHolds(t *testing.T) {
	for name, held := range map[string]string{
		"journal chunk":   `UPDATE session_chunks SET metadata=metadata||'{"journal_content":"x"}'`,
		"held content":    `UPDATE session_chunks SET metadata=metadata||'{"hold_content":"x"}'`,
		"journal session": `UPDATE sessions SET journal_generation='1'`,
		"record":          `UPDATE session_chunks SET kind='native_record'`,
	} {
		t.Run(name, func(t *testing.T) {
			f, _, handle := newUpload(t)
			f.exec(held)
			if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) {
				t.Fatalf("%+v", got)
			}
			if f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND staging_purge_at IS NULL AND metadata->'owner_cancelled' IS NULL") != 1 {
				t.Fatal("a request that has to wait changed the upload")
			}
		})
	}
}

func TestOwnerCancelWaitsForPartsStillArriving(t *testing.T) {
	f, _, _ := newUpload(t)
	handle := "bp_go_" + strings.Repeat("b", 64)
	f.exec("INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys) VALUES ($1,repeat('c',64),1,$2,'{k}')", f.uid, handle)
	if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) {
		t.Fatalf("%+v", got)
	}
	if got := postCancel(t, f.edge, "stranger", handle); !got.is(sessionstore.CancelAbsent, false) {
		t.Fatalf("stranger: %+v", got)
	}
}

// A worker that settles holds the chunk. The request changes nothing then, and the phone asks again.
func TestOwnerCancelDoesNotWaitForASettlingWorker(t *testing.T) {
	f, _, handle := newUpload(t)
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT FROM session_chunks FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	busy := f.cancel(handle)
	if err = tx.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if !busy.is(sessionstore.CancelBusy, false) || f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND staging_purge_at IS NULL") != 1 {
		t.Fatalf("busy: %+v", busy)
	}
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("asked again: %+v", got)
	}
}

// The staged copy stays under a legal hold, and the answer does not claim that it is gone.
func TestOwnerCancelKeepsHeldAudio(t *testing.T) {
	f, _, handle := newUpload(t)
	f.cancel(handle)
	f.erase(func(context.Context, string) (bool, func(context.Context) error, error) { return true, nil, nil }, nil)
	f.erase(func(context.Context, string) (bool, func(context.Context) error, error) {
		return false, nil, errors.New("unreadable")
	}, errors.New("unreadable"))
	if got := f.cancel(handle); f.staged() != 1 || !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%d staged: %+v", f.staged(), got)
	}
	f.publishAll()
	f.erase(noHold, nil)
	if got := f.cancel(handle); f.card() || f.staged() != 0 || !got.is(sessionstore.CancelStopped, true) {
		t.Fatalf("%d staged after the hold: %+v", f.staged(), got)
	}
}

func TestOwnerCancelRetriesAFailedErasure(t *testing.T) {
	f, _, handle := newUpload(t)
	f.cancel(handle)
	f.publishAll()
	f.erase(noHold, sessionprivacy.ErrStorage)
	if got := f.cancel(handle); f.staged() != 1 || !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%d staged: %+v", f.staged(), got)
	}
	f.erase(noHold, nil)
	if got := f.cancel(handle); f.staged() != 0 || !got.is(sessionstore.CancelStopped, true) {
		t.Fatalf("%d staged: %+v", f.staged(), got)
	}
}
