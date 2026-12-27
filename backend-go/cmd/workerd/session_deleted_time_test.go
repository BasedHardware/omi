package main

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// deletedTimeOwner writes what "owner" deleted, as the Support command does, and lets the store see it.
type deletedTimeOwner struct {
	t     *testing.T
	store *sessionstore.Store
	db    docstoretest.Bench
}

func timeSpan(start, end int64) map[string]any {
	row := map[string]any{"start": nil, "end": time.Unix(end, 0), "set_at": time.Unix(end, 0)}
	if start > 0 {
		row["start"] = time.Unix(start, 0)
	}
	return row
}

func (d deletedTimeOwner) set(fields map[string]any) {
	d.t.Helper()
	document := map[string]any{"version": 1, "revision": 1, "spans": []any{}, "passes": []any{}, "lifted": []any{}}
	maps.Copy(document, fields)
	if _, err := d.db.Raw.Doc("users/owner/deletion_times/current").Set(d.t.Context(), document); err != nil {
		d.t.Fatal(err)
	}
	project := strings.Split(d.db.Raw.Doc("users/owner").Path, "/")[1]
	reader, err := docstore.OpenDeletionReader(d.t.Context(), docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		d.t.Fatal(err)
	}
	d.t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			d.t.Error(err)
		}
	})
	d.store.DeletedTimes = nil
	holdDeletedTime(d.t.Context(), config{session: sessionConfig{deletedTime: true}}, d.store, reader, docstore.DeletedTimeEvents{})
	if d.store.DeletedTimes != reader {
		d.t.Fatal("deleted time watcher was not installed")
	}
	d.store.ReadDeletion = reader.Deleted
}

// everything is the owner's request to delete all sound recorded so far. The fixtures record before it.
func (d deletedTimeOwner) everything() {
	d.t.Helper()
	d.set(map[string]any{"spans": []any{timeSpan(0, 100_000)}})
}

func (d deletedTimeOwner) letThrough(start, end int64) {
	d.t.Helper()
	d.set(map[string]any{"spans": []any{timeSpan(0, 100_000)}, "passes": []any{timeSpan(start, end)}})
}

// listed returns the rows that Support sees.
func (d deletedTimeOwner) listed() []map[string]any {
	d.t.Helper()
	docs, err := d.db.Raw.Collection("users/owner/deletion_held").Documents(d.t.Context()).GetAll()
	if err != nil {
		d.t.Fatal(err)
	}
	var rows []map[string]any
	for _, doc := range docs {
		rows = append(rows, doc.Data())
	}
	return rows
}

func (f *handoverFixture) deletedTime() deletedTimeOwner {
	return deletedTimeOwner{f.t, f.gpu.store, f.db}
}

func (f *handoverFixture) wantHeld() {
	f.t.Helper()
	f.want(session.Pending, session.GPU)
	if attempts, seconds := f.waiting(); attempts != 0 || seconds < 3500 || seconds > 3700 {
		f.t.Fatalf("attempts %d, next pass in %.0f s", attempts, seconds)
	}
}

// The GPU gets nothing from a deleted time, through more passes than the attempt cap. Support sees the piece once.
func TestDeletedTimeKeepsSoundFromTheGPU(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	deleted := f.deletedTime()
	deleted.everything()
	for range 5 {
		if leases := f.pull(); len(leases) != 0 {
			t.Fatal("sound from a deleted time reached the GPU")
		}
		f.wantHeld()
		f.exec("UPDATE session_chunks SET ready_at=now()")
	}
	rows := deleted.listed()
	if len(rows) != 1 || rows[0]["what"] != "piece" || rows[0]["start"] != 100.0 || rows[0]["seconds"] != 10.0 ||
		rows[0]["reason"] != "deleted_time" || rows[0]["last_at"] == nil || f.deletes.Load() != 0 {
		t.Fatalf("listed: %v, %d deletes", rows, f.deletes.Load())
	}
	deleted.letThrough(95, 115)
	if len(f.pull()) != 1 {
		t.Fatal("a piece that a person let through still waits")
	}
}

// What waits keeps nobody else's piece waiting, nor the owner's own from another time.
func TestDeletedTimeHoldsOnlyItsOwnPieces(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	const later = 1_000_000
	for _, at := range []float64{later, later + 20} {
		f.tenant(func(a queue.Admitting) error {
			key := parkedKey(at)
			_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: key, CaptureStart: at, CaptureEnd: at + 10,
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: handoverURI("owner", key), Generation: 7}, Metadata: json.RawMessage(`{"engine_epoch":1,"client_device_id":"ios_1"}`)})
			return err
		})
	}
	f.deletedTime().everything()
	var got []string
	for range 4 {
		for _, lease := range f.pull() {
			got = append(got, lease.Segment)
		}
	}
	if len(got) != 2 || got[0] != string(parkedKey(later)) || got[1] != string(parkedKey(later+20)) {
		t.Fatalf("leased %v", got)
	}
	f.wantHeld()
}

// The time is set while the worker already has the piece: before its grant, or between grant and model.
func TestDeletedTimeStopsALeasedPiece(t *testing.T) {
	for _, when := range []string{"authorize", "recheck"} {
		t.Run(when, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			lease, ok := f.pull()[0].lease()
			if !ok {
				t.Fatal("no lease")
			}
			ask := f.gpu.Authorize
			if when == "recheck" {
				if grant, err := f.gpu.Authorize(t.Context(), lease); err != nil || !grant.Allowed {
					t.Fatalf("grant: %+v %v", grant, err)
				}
				if grant, err := f.gpu.Recheck(t.Context(), lease); err != nil || !grant.Allowed {
					t.Fatalf("recheck: %+v %v", grant, err)
				}
				ask = f.gpu.Recheck
			}
			f.deletedTime().everything()
			grant, err := ask(t.Context(), lease)
			if err != nil || grant.Allowed || grant.RetryAfter != time.Hour || grant.Reason == "" {
				t.Fatalf("grant: %+v %v", grant, err)
			}
			if when == "recheck" {
				// The worker gives a granted piece back for as long as it was told.
				receipt, err := f.gpu.Settle(t.Context(), batch.Settlement{Lease: lease, Action: rules.ComputeDefer, RetryAfter: grant.RetryAfter})
				if err != nil || !receipt.Changed {
					t.Fatalf("defer: %+v %v", receipt, err)
				}
			}
			f.wantHeld()
		})
	}
}

// Far from every deleted time only the sender decides: a phone marks a time it guessed, a Mac upload does not, and what
// the server recorded live needs no mark. Both checks say the same, and a person can let the single piece through.
func TestDeletedTimeProvesTheTimeByItsSender(t *testing.T) {
	const far = 1_000_000
	key := parkedKey(far)
	for name, c := range map[string]struct {
		kind     session.Kind
		metadata string
		waits    bool
	}{
		"iPhone":                {session.ExternalUpload, `{"client_device_id":"ios_1"}`, false},
		"Android":               {session.WAL, `{"client_device_id":"android_1"}`, false},
		"platform only":         {session.ExternalUpload, `{"client_platform":"ios"}`, false},
		"Mac upload":            {session.ExternalUpload, `{"client_device_id":"macos_1"}`, true},
		"platform wins":         {session.ExternalUpload, `{"client_platform":"macos","client_device_id":"ios_1"}`, true},
		"nobody":                {session.ExternalUpload, `{}`, true},
		"live on the Mac":       {session.NativeRecord, `{"client_device_id":"macos_1"}`, false},
		"phone with lost clock": {session.ExternalUpload, `{"client_device_id":"ios_1","untrusted_capture":true}`, true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.tenant(func(a queue.Admitting) error {
				_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: key, CaptureStart: far, CaptureEnd: far + 10,
					State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: handoverURI("owner", key), Generation: 7}, Metadata: json.RawMessage(`{}`)})
				return err
			})
			if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET kind=$1,metadata=$2", c.kind, c.metadata); err != nil {
				t.Fatal(err)
			}
			deleted := f.deletedTime()
			deleted.everything()
			waits := func() (gpu, vendor bool) {
				f.tenant(func(a queue.Admitting) error {
					if err := f.gpu.store.CheckDeletedTime(t.Context(), a, key); err != nil {
						if !errors.Is(err, sessionstore.ErrDeletedTime) {
							return err
						}
						gpu = true
					}
					vendor = f.gpu.store.CheckVendorDeletion(t.Context(), a, key, "") != nil
					return nil
				})
				return gpu, vendor
			}
			if gpu, vendor := waits(); gpu != c.waits || vendor != c.waits {
				t.Fatalf("GPU waits %t, vendor waits %t", gpu, vendor)
			}
			if !c.waits {
				return
			}
			rows, err := deleted.db.Raw.Collection("users/owner/deletion_held").Documents(t.Context()).GetAll()
			if err != nil || len(rows) != 1 || rows[0].Data()["reason"] != "no_sure_date" {
				t.Fatalf("listed: %v %v", rows, err)
			}
			deleted.set(map[string]any{"spans": []any{timeSpan(0, 100_000)}, "items": []any{map[string]any{"item": rows[0].Ref.ID}}})
			if gpu, vendor := waits(); gpu || vendor {
				t.Fatalf("let through: GPU waits %t, vendor waits %t", gpu, vendor)
			}
		})
	}
}

// An upload that came in before the servers knew the time passed a door that did not look at its app. Its time proves
// nothing, whatever it says. A session of which every part waits gets no card.
func TestDeletedTimeProvesNoUploadFromBeforeItWasSet(t *testing.T) {
	const phone = `{"client_platform":"ios"}`
	for name, c := range map[string]struct {
		kind     session.Kind
		metadata string
		set      any
		waits    bool
	}{
		"long before":           {session.ExternalUpload, phone, time.Now().Add(-2 * time.Hour), false},
		"within the hour":       {session.ExternalUpload, phone, time.Now().Add(-59 * time.Minute), true},
		"set later":             {session.WAL, phone, time.Now().Add(time.Minute), true},
		"live":                  {session.NativeRecord, `{"client_platform":"macos"}`, time.Now(), false},
		"a hold kept it first":  {session.ExternalUpload, `{"client_platform":"ios","hold_accepted_at":"2026-01-01T00:00:00+00:00"}`, time.Now().Add(-2 * time.Hour), true},
		"held after that":       {session.ExternalUpload, `{"client_platform":"ios","hold_accepted_at":"2026-01-01T00:00:00+00:00"}`, time.Unix(100_000, 0), false},
		"held, but not when":    {session.ExternalUpload, `{"client_platform":"ios","hold_accepted_at":"May"}`, time.Unix(100_000, 0), true},
		"nobody knows when set": {session.ExternalUpload, phone, nil, true},
	} {
		t.Run(name, func(t *testing.T) {
			p := &publishing{parkedOwner: newParkedOwner(t)}
			deleted := deletedTimeOwner{t, p.store, vendorDeletionDB(t, p.store)}
			const far = 1_000_000
			p.mustAdmit(parkedEpoch, "new", far, true)
			lease := p.claim(far)
			if _, err := p.pool.Exec(t.Context(), "UPDATE session_chunks SET kind=$1,metadata=metadata||$2::jsonb", c.kind, c.metadata); err != nil {
				t.Fatal(err)
			}
			span := timeSpan(0, 100_000)
			span["set_at"] = c.set
			deleted.set(map[string]any{"spans": []any{span}})
			err := p.tenant(func(a queue.Admitting) error {
				gpu := p.store.CheckDeletedTime(t.Context(), a, lease.Chunk.Key)
				vendor := p.store.CheckVendorDeletion(t.Context(), a, lease.Chunk.Key, "")
				if errors.Is(gpu, sessionstore.ErrDeletedTime) != c.waits || (vendor != nil) != c.waits {
					t.Errorf("GPU: %v, vendor: %v", gpu, vendor)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := p.pass(lease.Chunk.SessionID); errors.Is(err, sessionstore.ErrDeletedTime) != c.waits || (p.cards == 0) != c.waits {
				t.Errorf("card: %v, %d cards", err, p.cards)
			}
			if rows := deleted.listed(); c.waits && (len(rows) != 1 || rows[0]["reason"] != "no_sure_date") || !c.waits && len(rows) != 0 {
				t.Errorf("listed: %v", rows)
			}
		})
	}
}

// The time is set while the model runs. The sound waits as it was. The text is thrown away, but not under a legal hold.
func TestDeletedTimeRefusesAFinishedResult(t *testing.T) {
	for name, c := range map[string]struct {
		hold map[string]any
		kept bool
	}{
		"no hold":   {nil, false},
		"released":  {map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": false}, false},
		"hold":      {map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": true}, true},
		"malformed": {map[string]any{"active": "no"}, true},
	} {
		t.Run(name, func(t *testing.T) { refusesAFinishedResult(t, c.hold, c.kept) })
	}
}

func refusesAFinishedResult(t *testing.T, hold map[string]any, kept bool) {
	t.Helper()
	k := newKeptAudio(t, false)
	if hold != nil {
		if _, err := k.db.Raw.Doc("legal_holds/owner").Set(t.Context(), hold); err != nil {
			t.Fatal(err)
		}
	}
	report := k.claimGPU(nil)
	report.Action, report.Evidence, report.Lease.JobKey = rules.ComputeComplete, rules.ComputeEvidence{}, "job"
	name := "results/" + strings.Repeat("0", 32)
	k.seal(name, "result", `{"audio_seconds":10,"speech_seconds":1,"words":[{"word":"word","timestamp":[0.1,0.5]}]}`)
	report.Result = &batch.ResultReceipt{Operation: queue.OperationID("job", "session-transcribe"), Outcome: rules.Success,
		Object: batch.ObjectRef{URI: "gs://fixture/" + k.prefix + name, Generation: 7}}
	k.deletedTime().everything()
	if receipt, err := k.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
		t.Fatalf("completion: %+v %v", receipt, err)
	}
	k.wantHeld()
	if row := k.want(session.Pending, session.GPU); len(row.Result) != 0 || strings.Contains(k.bucket.names(), "results/") != kept || !strings.Contains(k.bucket.names(), k.prefix+"audio") {
		t.Fatalf("result %q, stored %q", row.Result, k.bucket.names())
	}
	if gate, err := k.db.Raw.Doc("go_session_erase_gates/owner").Get(t.Context()); err == nil && gate.Exists() {
		t.Fatal("the gate is still closed")
	}
}

// publishing counts the cards a session gets.
type publishing struct {
	*parkedOwner
	cards int
}

func (p *publishing) Initialize(ctx context.Context, a queue.Admitting, s session.Session) (session.Conversation, error) {
	p.cards++
	return p.parkedOwner.Initialize(ctx, a, s)
}

func (p *publishing) pass(id string) error {
	return p.tenant(func(a queue.Admitting) error {
		return p.store.Publish(p.t.Context(), a, id, time.Now().Add(time.Hour), p)
	})
}

// Text that was ready before the time was set reaches no card, and a recording that waits whole gets none.
func TestDeletedTimeStopsTextThatIsReady(t *testing.T) {
	p := &publishing{parkedOwner: newParkedOwner(t)}
	deleted := deletedTimeOwner{t, p.store, vendorDeletionDB(t, p.store)}
	p.mustAdmit(parkedEpoch, "old", 100, true)
	lease := p.claim(100)
	if !p.settle(lease) {
		t.Fatal("not settled")
	}
	deleted.everything()
	for range 3 {
		if err := p.pass(lease.Chunk.SessionID); !errors.Is(err, sessionstore.ErrDeletedTime) || sessionFailureCause(err) != "deleted_time" {
			t.Fatalf("publish: %v", err)
		}
	}
	if p.cards != 0 || len(p.flushed) != 0 || len(deleted.listed()) != 1 {
		t.Fatalf("%d cards, %d pieces published, %d listed", p.cards, len(p.flushed), len(deleted.listed()))
	}
	deleted.letThrough(95, 115)
	for range 2 { // the card, then its text
		if err := p.pass(lease.Chunk.SessionID); err != nil {
			t.Fatal(err)
		}
	}
	if p.cards != 1 || len(p.flushed) != 1 {
		t.Fatalf("let through: %d cards, %d pieces", p.cards, len(p.flushed))
	}
}

// A card that is already there gets no more text from a deleted time. It is never written with a gap, and what it
// showed before holds up nothing that a person let through.
func TestDeletedTimeAddsNothingToACardThatIsThere(t *testing.T) {
	p := &publishing{parkedOwner: newParkedOwner(t)}
	deleted := deletedTimeOwner{t, p.store, vendorDeletionDB(t, p.store)}
	p.mustAdmit(parkedEpoch, "first", 100, true)
	first := p.claim(100)
	p.settle(first)
	p.publish(first.Chunk.SessionID)
	p.mustAdmit(parkedEpoch, "second", 130, true)
	second := p.claim(130)
	if second.Chunk.SessionID != first.Chunk.SessionID {
		t.Fatal("not one recording")
	}
	p.settle(second)
	deleted.everything()
	p.flushed = nil
	if err := p.pass(first.Chunk.SessionID); !errors.Is(err, sessionstore.ErrDeletedTime) || len(p.flushed) != 0 {
		t.Fatalf("publish: %v, %d pieces", err, len(p.flushed))
	}
	deleted.letThrough(125, 140)
	if err := p.pass(first.Chunk.SessionID); err != nil || len(p.flushed) != 2 {
		t.Fatalf("let through: %v, %d pieces", err, len(p.flushed))
	}
}

// A time that cannot be read lets nothing pass, and is asked for again soon.
func TestUnreadableDeletedTimeLetsNothingPass(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	deleted := f.deletedTime()
	deleted.set(map[string]any{"spans": "damaged"})
	if len(f.pull()) != 0 {
		t.Fatal("leased without an answer")
	}
	if attempts, seconds := f.waiting(); attempts != 0 || seconds <= 0 || seconds > 60 {
		t.Fatalf("attempts %d, next pass in %.0f s", attempts, seconds)
	}
	p := &publishing{parkedOwner: newParkedOwner(t)}
	db := vendorDeletionDB(t, p.store)
	p.mustAdmit(parkedEpoch, "old", 100, true)
	lease := p.claim(100)
	p.settle(lease)
	deletedTimeOwner{t, p.store, db}.set(map[string]any{"spans": "damaged"})
	if err := p.pass(lease.Chunk.SessionID); err == nil || p.cards != 0 {
		t.Fatalf("published without an answer: %v, %d cards", err, p.cards)
	}
}
