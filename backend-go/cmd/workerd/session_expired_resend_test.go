package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// agedObjects is the create-only bucket: a name keeps its first copy, and a generation is its creation time.
type agedObjects struct {
	mu        sync.Mutex
	staged    map[session.IdempotencyKey]int64
	replaced  int
	onReplace func()
	held      bool
}

func (o *agedObjects) ref(a queue.Admitting, key session.IdempotencyKey) session.ObjectRef {
	return session.ObjectRef{URI: handoverURI(a.Tenant(), key), Generation: o.staged[key]}
}

func (o *agedObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, _ []byte) (session.ObjectRef, error) {
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.staged[key] == 0 {
		o.staged[key] = time.Now().UnixMicro()
	}
	return o.ref(a, key), nil
}

func (o *agedObjects) Restage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, old session.ObjectRef, _ []byte) (session.ObjectRef, bool, error) {
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.staged[key] == 0 || o.staged[key] == old.Generation && !o.held {
		o.staged[key] = time.Now().UnixMicro()
		o.replaced++
		if o.onReplace != nil {
			o.onReplace()
		}
	}
	return o.ref(a, key), o.held, nil
}

func (*agedObjects) Open(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) ([]byte, error) {
	return nil, errors.New("unused")
}
func (*agedObjects) Delete(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) error {
	return nil
}

// resendFixture is a phone that sends clips of ten seconds under the edge's allowance decision.
type resendFixture struct {
	*handoverFixture
	objects *agedObjects
}

func newResendFixture(t *testing.T) *resendFixture {
	t.Helper()
	f := &resendFixture{handoverFixture: newHandoverFixture(t), objects: &agedObjects{staged: map[session.IdempotencyKey]int64{}}}
	f.gpu.store.Plans = &sessionstore.PlanReader{Clock: clock.System{}}
	return f
}

func clipAt(start float64) session.Audio {
	return session.Audio{Bytes: []byte("clip"), CaptureStart: start, Duration: 10, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":1,"client_device_id":"ios_0123abcd"}`)}
}

func (f *resendFixture) send(left int64, clips ...session.Audio) (session.UploadReceipt, error) {
	return f.sendBy(f.t.Context(), time.Time{}, left, clips...)
}

func (f *resendFixture) sendBy(ctx context.Context, acceptBy time.Time, left int64, clips ...session.Audio) (session.UploadReceipt, error) {
	now := time.Now().UTC()
	intake := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: f.objects}
	return intake.AdmitUpload(ctx, "owner", clips, session.UploadDetails{Files: len(clips), Lane: "backfill", AcceptBy: acceptBy,
		Plan: &session.PlanObservation{Plan: "basic", Now: now}, Allowance: &session.AllowanceClaim{Seconds: left, Period: now.Format("2006-01")}})
}

func (f *resendFixture) mustSend(left int64, clips ...session.Audio) session.UploadReceipt {
	f.t.Helper()
	receipt, err := f.send(left, clips...)
	if err != nil {
		f.t.Fatal(err)
	}
	return receipt
}

// expireHolds ages every hold and its staged copy past six days, then expires it through the worker's own claim.
func (f *resendFixture) expireHolds() {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 second' WHERE allowance_deadline IS NOT NULL AND state='pending'")
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		if leases, err := f.gpu.store.Claim(f.t.Context(), route, 4, 7200, time.Minute); err != nil || len(leases) != 0 {
			f.t.Fatalf("claimed held audio: %v %v", leases, err)
		}
	}
	const age = 6*24*time.Hour + time.Hour
	for key := range f.objects.staged {
		f.objects.staged[key] -= age.Microseconds()
	}
	if _, err := f.pool.Exec(f.t.Context(), "UPDATE session_chunks SET object_generation=object_generation-$1", age.Microseconds()); err != nil {
		f.t.Fatal(err)
	}
}

func (f *resendFixture) one(query string) (n float64) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), query).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

func (f *resendFixture) reserved() float64 {
	f.t.Helper()
	return f.one("SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key LIKE 'monthly:%'")
}

func (f *resendFixture) status(handle string) (out sessionstore.UploadStatus, withheld bool) {
	f.t.Helper()
	f.tenant(func(a queue.Admitting) error {
		var err error
		if out, err = f.gpu.store.Status(f.t.Context(), a, handle); err == nil {
			withheld, err = f.gpu.store.ReopenableUpload(f.t.Context(), a, handle)
		}
		return err
	})
	return out, withheld
}

// transcribe settles every claimable GPU chunk with four seconds of speech and returns how many there were.
func (f *resendFixture) transcribe() (n int) {
	f.t.Helper()
	for {
		// One claim takes chunks of one session.
		leases, err := f.gpu.store.Claim(f.t.Context(), session.GPU, 8, 7200, time.Minute)
		if err != nil {
			f.t.Fatal(err)
		}
		if len(leases) == 0 {
			return n
		}
		n += len(leases)
		f.tenant(func(a queue.Admitting) error {
			for _, held := range leases {
				if granted, err := f.gpu.store.Authorize(f.t.Context(), a, held.Chunk.Key, held.Reservation()); err != nil || !granted {
					f.t.Fatalf("grant: %t %v", granted, err)
				}
				if _, err := f.gpu.store.Settle(f.t.Context(), a, held.Chunk.Key, held.Reservation(),
					session.Result{Payload: json.RawMessage(`{"words":[]}`), SpeechSeconds: 4, Paid: true}); err != nil {
					return err
				}
			}
			return nil
		})
	}
}

func TestExpiredHoldIsTranscribedWhenSentAgainWithMinutes(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	if status, withheld := f.status(handle); status.Reason != "allowance_held" || withheld {
		t.Fatalf("first upload: %+v withheld %t", status, withheld)
	}
	f.expireHolds()
	old := f.want(session.Failed, session.GPU).Object.Generation
	// Released phones retry on this answer, and the receipt must let the retry through.
	if status, withheld := f.status(handle); status.Status != "failed" || status.Reason != "allowance_expired" || !withheld {
		t.Fatalf("expired: %+v withheld %t", status, withheld)
	}
	if got := f.reserved(); got != 0 {
		t.Fatalf("an expired hold keeps %v seconds", got)
	}
	receipt := f.mustSend(600, clipAt(handoverKeyStart))
	row := f.want(session.Pending, session.GPU)
	if !receipt.Inserted || receipt.Handle != handle || row.Object.Generation <= old || f.objects.replaced != 1 || f.reserved() != 10 {
		t.Fatalf("resend: %+v object %+v reserved %v", receipt, row.Object, f.reserved())
	}
	if status, withheld := f.status(handle); status.Status != "queued" || withheld {
		t.Fatalf("receipt after the resend: %+v withheld %t", status, withheld)
	}
	if n := f.transcribe(); n != 1 {
		t.Fatalf("claimed %d", n)
	}
	f.want(session.Complete, session.GPU)
	if again := f.mustSend(600, clipAt(handoverKeyStart)); again.Inserted || f.objects.replaced != 1 || f.transcribe() != 0 {
		t.Fatalf("completed audio reopened: %+v", again)
	}
	f.publishPendingSpeech()
	if calls, speech, monthly := f.one("SELECT paid_calls FROM owner_usage"), f.one("SELECT speech_seconds FROM owner_usage"),
		f.one("SELECT sum(seconds) FROM session_audio_reservations WHERE request_key LIKE 'speech:%'"); calls != 1 || speech != 4 || monthly != 4 || f.reserved() != 4 {
		t.Fatalf("charged %v calls, %v and %v seconds, %v reserved", calls, speech, monthly, f.reserved())
	}
}

func TestExpiredHoldIsHeldOnceWhenSentAgainWithoutMinutes(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds()
	f.mustSend(0, clipAt(handoverKeyStart))
	const deadline = "SELECT extract(epoch FROM allowance_deadline)::float8 FROM session_chunks WHERE ready_at='infinity' AND settled_at IS NULL"
	first := f.one(deadline)
	if left := first - float64(time.Now().Unix()); left < 5.9*86400 || left > 6*86400+60 {
		t.Fatalf("held for %v s, want the ordinary six days", left)
	}
	if status, withheld := f.status(handle); status.Reason != "allowance_held" || status.Failed != 0 || withheld {
		t.Fatalf("held again: %+v withheld %t", status, withheld)
	}
	for range 3 {
		if f.mustSend(0, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 0 {
			t.Fatal("a held chunk was admitted again")
		}
	}
	if f.one(deadline) != first || f.objects.replaced != 1 || f.reserved() != 0 {
		t.Fatalf("hold moved or charged: replaced %d reserved %v", f.objects.replaced, f.reserved())
	}
	// The new hold ends like the first one, and the audio can still be sent again.
	f.expireHolds()
	f.want(session.Failed, session.GPU)
	if f.mustSend(600, clipAt(handoverKeyStart)); f.transcribe() != 1 {
		t.Fatal("second expiry was final")
	}
}

// A phone does not send held audio again, so an upgrade during the second hold goes through the paid release.
func TestPaidReleaseCoversAHoldThatWasSentAgain(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	f.mustSend(0, clipAt(handoverKeyStart))
	f.expireHolds()
	f.mustSend(0, clipAt(handoverKeyStart))
	f.gpu.store.Plans.Docs = f.db.Store
	now := time.Now().UTC()
	f.tenant(func(a queue.Admitting) error {
		out, err := f.gpu.store.ProcessHeld(t.Context(), a, "upgrade", sessionstore.AudioPlan{Plan: "unlimited", PaidUntil: now.Add(time.Hour).Unix(), Now: now})
		if err == nil && out.State != "processing" {
			t.Errorf("release: %+v", out)
		}
		return err
	})
	if n := f.transcribe(); n != 1 {
		t.Fatalf("transcribed %d", n)
	}
}

func TestConcurrentResendsOfAnExpiredHoldMakeOneJob(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	f.mustSend(0, clipAt(handoverKeyStart))
	f.expireHolds()
	// A released phone regroups its files, so the same clip arrives under two handles.
	var group sync.WaitGroup
	inserted, failures := make([]bool, 2), make([]error, 2)
	for i, clips := range [][]session.Audio{{clipAt(handoverKeyStart)}, {clipAt(handoverKeyStart), clipAt(5000)}} {
		group.Go(func() {
			receipt, err := f.send(600, clips...)
			inserted[i], failures[i] = receipt.Inserted, err
		})
	}
	group.Wait()
	if err := errors.Join(failures...); err != nil || !slices.Contains(inserted, true) {
		t.Fatalf("resends: %v %v", inserted, err)
	}
	if f.objects.replaced != 1 || f.reserved() != 20 {
		t.Fatalf("replaced %d, reserved %v", f.objects.replaced, f.reserved())
	}
	// Settling gives back the seconds that held no speech.
	if n := f.transcribe(); n != 2 || f.reserved() != 8 {
		t.Fatalf("transcribed %d, reserved %v", n, f.reserved())
	}
	if f.one("SELECT count(*) FROM session_chunks WHERE state='complete'") != 2 || f.one("SELECT paid_calls FROM owner_usage") != 2 {
		t.Fatal("a clip was transcribed or charged twice")
	}
}

// The new copy is in the bucket before the upload is admitted. If that fails, the row still names it, so a
// deletion and the lost-notice check find it, and the next resend takes it as it is.
func TestFailedResendLeavesTheRowOnTheNewCopy(t *testing.T) {
	t.Parallel()
	t.Run("too late to admit", func(t *testing.T) {
		failedResend(t, session.ErrExpired, time.Now().Add(-time.Second), false)
	})
	t.Run("phone hung up", func(t *testing.T) { failedResend(t, context.Canceled, time.Time{}, true) })
}

func failedResend(t *testing.T, want error, acceptBy time.Time, hangUp bool) {
	t.Helper()
	f := newResendFixture(t)
	f.mustSend(0, clipAt(handoverKeyStart))
	f.expireHolds()
	before := f.want(session.Failed, session.GPU)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	if hangUp {
		f.objects.onReplace = cancel
	}
	if _, err := f.sendBy(ctx, acceptBy, 600, clipAt(handoverKeyStart)); !errors.Is(err, want) {
		t.Fatalf("failed resend: %v", err)
	}
	after := f.want(session.Failed, session.GPU)
	if f.objects.replaced != 1 || after.Object.Generation == before.Object.Generation || after.Object.Generation != f.objects.staged[after.Key] {
		t.Fatalf("replaced %d: row had %d, has %d, bucket has %d", f.objects.replaced, before.Object.Generation,
			after.Object.Generation, f.objects.staged[after.Key])
	}
	if !f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.objects.replaced != 1 || f.reserved() != 10 {
		t.Fatalf("next resend: replaced %d, reserved %v", f.objects.replaced, f.reserved())
	}
	if got := f.want(session.Pending, session.GPU); got.Object != after.Object || f.transcribe() != 1 {
		t.Fatalf("transcribed another copy: %+v", got.Object)
	}
}

func TestResendKeepsOtherFailuresOfHeldAudioClosed(t *testing.T) {
	t.Parallel()
	refuse := func(f *resendFixture, lift bool) {
		for i, refused := range []bool{true, false} {
			if refused || lift {
				if err := f.privacy.Apply(f.t.Context(), sessionprivacy.Notice{UID: "owner", Generation: int64(i + 1),
					Revision: time.Unix(int64(1000+i), 0), Refused: refused, PurgeStaging: refused}); err != nil {
					f.t.Fatal(err)
				}
			}
		}
	}
	purge := func(f *resendFixture) {
		f.exec("UPDATE session_chunks SET staging_purge_at=NULL,object_uri=NULL,object_generation=NULL WHERE staging_purge_at IS NOT NULL")
	}
	due := func(f *resendFixture) {
		f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 second'")
	}
	for name, tc := range map[string]struct {
		fail    func(*resendFixture)
		refused bool // the upload itself is refused
	}{
		"settled before its deadline": {fail: func(f *resendFixture) { f.exec("UPDATE session_chunks SET state='failed',settled_at=now()") }},
		"deleted before its deadline": {fail: func(f *resendFixture) {
			f.exec("UPDATE session_chunks SET state='failed',settled_at=now()")
			f.exec("UPDATE sessions SET deleted_at=now()")
		}},
		"expired, then deleted": {fail: func(f *resendFixture) { f.expireHolds(); f.exec("UPDATE sessions SET deleted_at=now()") }},
		"expired, then a deletion is queued": {fail: func(f *resendFixture) {
			f.expireHolds()
			f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions")
		}},
		"refused after its deadline, then lifted": {fail: func(f *resendFixture) { due(f); refuse(f, true) }},
		"refused, cleaned up, then lifted":        {fail: func(f *resendFixture) { due(f); refuse(f, true); purge(f) }},
		"expired, then refused and lifted":        {fail: func(f *resendFixture) { f.expireHolds(); refuse(f, true) }},
		"expired, then refused":                   {fail: func(f *resendFixture) { f.expireHolds(); refuse(f, false) }, refused: true},
		"journal audio, which has its own way back": {fail: func(f *resendFixture) {
			f.expireHolds()
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"journal_content":"x"}'`)
		}},
		"failed without a hold": {fail: func(f *resendFixture) {
			f.exec("UPDATE session_chunks SET state='failed',settled_at=now(),allowance_deadline=NULL,ready_at=now(),attempts=3")
		}},
		"sent and lost": {fail: func(f *resendFixture) {
			f.exec(`UPDATE session_chunks SET state='failed',settled_at=now(),allowance_deadline=now()-interval '1 second',
				reservation='1',reserved_at=now(),authorized_at=now(),paid=true`)
		}},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
			tc.fail(f)
			receipt, err := f.send(600, clipAt(handoverKeyStart))
			if tc.refused != errors.Is(err, queue.ErrErased) || !tc.refused && err != nil || receipt.Inserted || f.objects.replaced != 0 || f.reserved() != 0 {
				t.Fatalf("resend: %+v %v, replaced %d, reserved %v", receipt, err, f.objects.replaced, f.reserved())
			}
			f.want(session.Failed, session.GPU)
			if status, withheld := f.status(handle); status.Status != "failed" || status.Reason != "" || withheld || f.transcribe() != 0 {
				t.Fatalf("status %+v withheld %t", status, withheld)
			}
		})
	}
}

func TestResendRedoesOnlyTheExpiredPartOfAnUpload(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	// The first clip had minutes, the second did not. The phone sends both in one upload.
	f.mustSend(5, clipAt(handoverKeyStart))
	if f.transcribe() != 1 {
		t.Fatal("first clip not transcribed")
	}
	f.mustSend(0, clipAt(5000))
	both := f.mustSend(0, clipAt(handoverKeyStart), clipAt(5000)).Handle
	f.expireHolds()
	if status, withheld := f.status(both); status.Failed != 1 || status.Total != 2 || !withheld {
		t.Fatalf("half expired: %+v withheld %t", status, withheld)
	}
	const done = "SELECT extract(epoch FROM settled_at)::float8 FROM session_chunks WHERE capture_start_s=100 AND state='complete'"
	settled := f.one(done)
	if !f.mustSend(600, clipAt(handoverKeyStart), clipAt(5000)).Inserted || f.objects.replaced != 1 || f.transcribe() != 1 {
		t.Fatalf("replaced %d", f.objects.replaced)
	}
	if f.one(done) != settled || f.one("SELECT paid_calls FROM owner_usage") != 2 || f.reserved() != 8 {
		t.Fatalf("finished words were redone, %v reserved", f.reserved())
	}
}

// The GPU failed one clip and the other expired. The first keeps the minutes it reserved, the second reserves its own.
func TestResendRedoesAGPUFailureBesideAnExpiredHold(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	f.mustSend(600, clipAt(handoverKeyStart))
	f.mustSend(0, clipAt(handoverKeyStart+11), clipAt(handoverKeyStart+22))
	f.exec("UPDATE session_chunks SET state='failed',attempts=3 WHERE allowance_deadline IS NULL")
	f.expireHolds()
	for range 2 {
		f.mustSend(600, clipAt(handoverKeyStart), clipAt(handoverKeyStart+11))
		// An older worker may still take the GPU failure's copy, so only the expired one is replaced.
		if f.objects.replaced != 1 || f.reserved() != 20 {
			t.Fatalf("replaced %d, reserved %v", f.objects.replaced, f.reserved())
		}
	}
	if gpu, vendor := f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND route='gpu'"),
		f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND route='modulate'"); gpu != 1 || vendor != 1 {
		t.Fatalf("%v GPU and %v vendor jobs", gpu, vendor)
	}
}

// A resend is routed as a new upload is, and keeps what binds the chunk to its recording.
func TestResendTakesTheNewRouteAndKeepsTheBinding(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	first := clipAt(handoverKeyStart)
	first.Route = session.Soniox
	first.Metadata = json.RawMessage(`{"engine_epoch":1,"language":"xx","fresh":true,"client_device_id":"ios_1","source":"omi","is_locked":true,"untrusted_capture":true,"recovery_id":"file-a","conversation_id":"","vendor_spans":[{"start":0,"end":9}]}`)
	f.mustSend(0, first)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"device_target":"gone","device_unsaved_since":"2026-01-01T00:00:00Z"}'`)
	f.expireHolds()
	next := clipAt(handoverKeyStart)
	next.Metadata = json.RawMessage(`{"engine_epoch":2,"language":"en","fresh":false,"client_device_id":"ios_2","source":"phone","is_locked":false,"conversation_id":"other"}`)
	f.mustSend(600, next)
	var meta map[string]any
	if err := json.Unmarshal(f.want(session.Pending, session.GPU).Metadata, &meta); err != nil {
		t.Fatal(err)
	}
	for key, want := range map[string]any{"engine_epoch": 2.0, "language": "en", "fresh": false, "vendor_spans": nil,
		"source": "omi", "is_locked": true, "untrusted_capture": true, "recovery_id": "file-a",
		"client_device_id": "ios_1", "conversation_id": "", "device_target": "gone", "device_unsaved_since": "2026-01-01T00:00:00Z", "free_reserved": 10.0} {
		if meta[key] != want {
			t.Errorf("%s = %v, want %v", key, meta[key], want)
		}
	}
}

// A worker from before this change matches the failed row and leaves it. Neither worker undoes the other.
func TestExpiredResendBesideAnOlderWorker(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds()
	f.gpu.store.SecondTranscriber = false // An older worker, and apid, never reopen this row.
	if f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.objects.replaced != 0 {
		t.Fatal("older worker changed the row")
	}
	f.want(session.Failed, session.GPU)
	f.gpu.store.SecondTranscriber = true
	f.mustSend(600, clipAt(handoverKeyStart))
	f.gpu.store.SecondTranscriber = false
	if f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.reserved() != 10 {
		t.Fatal("older worker admitted the audio twice")
	}
	if status, _ := f.status(handle); status.Status != "queued" || f.transcribe() != 1 {
		t.Fatalf("older worker could not finish it: %+v", status)
	}
}

// An owner who left Go and came back sends the same file at a later epoch, whose receipt is new.
func TestExpiredHoldIsSentAgainAtALaterEpoch(t *testing.T) {
	t.Parallel()
	f := newResendFixture(t)
	content := string(session.OriginalKey("content", 1))
	key := session.Key("owner", handoverKeyStart, sha256.Sum256([]byte("clip")))
	at := func(epoch, left int64) session.UploadReceipt {
		t.Helper()
		now := time.Now().UTC()
		receipt, err := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: f.objects}.AdmitUpload(t.Context(), "owner",
			[]session.Audio{clipAt(handoverKeyStart)}, session.UploadDetails{Files: 1, Lane: "backfill", ContentID: content, EngineEpoch: epoch,
				Keys: []session.IdempotencyKey{key}, Plan: &session.PlanObservation{Plan: "basic", Now: now},
				Allowance: &session.AllowanceClaim{Seconds: left, Period: now.Format("2006-01")}})
		if err != nil {
			t.Fatal(err)
		}
		return receipt
	}
	at(1, 0)
	f.expireHolds()
	if _, err := f.gpu.store.SealEpoch(t.Context(), "owner", 1); err != nil {
		t.Fatal(err)
	}
	if !at(2, 600).Inserted || f.transcribe() != 1 {
		t.Fatal("not reopened at the later epoch")
	}
}
