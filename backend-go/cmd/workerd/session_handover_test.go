package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type handoverFixture struct {
	t       *testing.T
	gpu     sessionGPU
	pool    *pgxpool.Pool
	privacy sessionprivacy.Store
	deletes atomic.Int32
}

// countingVendor answers every send with the same transcript.
type countingVendor struct {
	sends int
	words []speech.Utterance
}

func (v *countingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	v.sends++
	return speech.Transcript{Utterances: v.words}, nil
}

func heardWords() []speech.Utterance {
	return []speech.Utterance{{Text: "word", Start: .1, End: .5, Speaker: "SPEAKER_00"}}
}

// restagedObjects stages a new generation per upload, as intake's create-only store would after a delete.
type restagedObjects struct{ staged int }

func (m *restagedObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, _ []byte) (session.ObjectRef, error) {
	m.staged++
	return session.ObjectRef{URI: handoverURI(a.Tenant(), key), Generation: int64(7 + m.staged)}, nil
}
func (*restagedObjects) Open(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) ([]byte, error) {
	return nil, errors.New("unused")
}
func (*restagedObjects) Delete(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) error {
	return nil
}

func handoverURI(uid string, key session.IdempotencyKey) string {
	return fmt.Sprintf("gs://fixture/batch-pipeline/test/session-staging/owners/%x/%s/audio", sha256.Sum256([]byte(uid)), key)
}

func newHandoverFixture(t *testing.T) *handoverFixture {
	t.Helper()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	store.SecondTranscriber = true
	f := &handoverFixture{t: t, pool: pool, privacy: privacy}
	codec := crypt.New(strings.Repeat("a", 32))
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodDelete {
			f.deletes.Add(1)
			w.WriteHeader(http.StatusNoContent)
			return
		}
		parts := strings.Split(r.URL.Path, "/")
		body, err := codec.Seal("owner", []byte("audio:"+parts[len(parts)-2]+":clip"))
		if err != nil {
			t.Error(err)
			return
		}
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	f.gpu = sessionGPU{store: store, queue: q, lease: time.Minute,
		objects: batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "test", Codec: codec}}
	return f
}

const handoverKeyStart = 100

func handoverKey() session.IdempotencyKey {
	return session.Key("owner", handoverKeyStart, sha256.Sum256([]byte("clip")))
}

func (f *handoverFixture) tenant(fn func(queue.Admitting) error) {
	f.t.Helper()
	if err := f.gpu.queue.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error { return fn(sc.Admitting()) }); err != nil {
		f.t.Fatal(err)
	}
}

// admit uploads ten seconds of audio to the GPU route, as a phone does.
func (f *handoverFixture) admit() {
	f.t.Helper()
	f.tenant(func(a queue.Admitting) error {
		key := handoverKey()
		_, _, err := f.gpu.store.Admit(f.t.Context(), a, session.Chunk{UID: "owner", Key: key,
			CaptureStart: handoverKeyStart, CaptureEnd: handoverKeyStart + 10, State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: handoverURI("owner", key), Generation: 7}, Metadata: json.RawMessage(`{"engine_epoch":1}`)})
		return err
	})
}

// claimGPU leases and authorizes the chunk and returns the worker's terminal failure report.
func (f *handoverFixture) claimGPU(speechSeconds *float64) batch.Settlement {
	f.t.Helper()
	leases, err := f.gpu.store.ClaimGPU(f.t.Context(), 1, 1, 7200, time.Minute, 3)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("GPU claim: %v %v", leases, err)
	}
	f.tenant(func(a queue.Admitting) error {
		granted, err := f.gpu.store.Authorize(f.t.Context(), a, handoverKey(), leases[0].Reservation())
		if !granted {
			f.t.Fatal("GPU grant refused")
		}
		return err
	})
	return batch.Settlement{Action: rules.ComputeFail,
		Lease:    batch.ExternalLease{Key: batch.UnitKey{OwnerID: "owner", SegmentID: string(handoverKey())}, Token: leases[0].Token},
		Evidence: rules.ComputeEvidence{WorkerFailure: []byte(`{"stage":"assemble_words","reason":"empty_asr"}`), SpeechSeconds: speechSeconds}}
}

func (f *handoverFixture) failGPU(speechSeconds *float64) batch.Settlement {
	f.t.Helper()
	report := f.claimGPU(speechSeconds)
	if _, err := f.gpu.Settle(f.t.Context(), report); err != nil {
		f.t.Fatal(err)
	}
	return report
}

func (f *handoverFixture) vendor(route session.Route, vendor *countingVendor) bool {
	f.t.Helper()
	leases, err := f.gpu.claimVendor(f.t.Context(), route)
	if err != nil {
		f.t.Fatal(err)
	}
	if len(leases) == 0 {
		return false
	}
	if err := f.gpu.executeVendor(f.t.Context(), f.t.Context(), leases[0], vendor); err != nil {
		f.t.Fatal(err)
	}
	return true
}

func (f *handoverFixture) want(state session.State, route session.Route) session.Chunk {
	f.t.Helper()
	var row session.Chunk
	f.tenant(func(a queue.Admitting) error {
		var err error
		row, err = f.gpu.store.Lookup(f.t.Context(), a, handoverKey())
		return err
	})
	if row.State != state || row.Route != route {
		f.t.Fatalf("chunk = %s on %s, want %s on %s", row.State, row.Route, state, route)
	}
	return row
}

func (f *handoverFixture) exec(query string) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), query); err != nil {
		f.t.Fatal(err)
	}
}

func TestHandoverPublishesVendorWords(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	report := f.failGPU(new(6.0))
	row := f.want(session.Pending, session.Modulate)
	if row.Object.Generation != 7 || f.deletes.Load() != 0 {
		t.Fatalf("staged audio not kept: %+v, %d deletes", row.Object, f.deletes.Load())
	}
	// A worker built before handovers reads only vendor_spans. Finding none, it
	// refuses the chunk before its grant, so an install overlap spends and fails nothing.
	var meta session.Metadata
	if err := json.Unmarshal(row.Metadata, &meta); err != nil || len(meta.VendorSpans) != 0 || len(meta.GPUHandover) != 1 {
		t.Fatalf("handover metadata: %s %v", row.Metadata, err)
	}
	// A replayed GPU report changes nothing.
	if _, err := f.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
		t.Fatalf("stale report: %v", err)
	}
	f.want(session.Pending, session.Modulate)
	vendor := &countingVendor{words: heardWords()}
	f.vendor(session.Modulate, vendor)
	row = f.want(session.Complete, session.Modulate)
	if _, err := f.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
		t.Fatalf("stale report after settlement: %v", err)
	}
	var revision, calls int
	var seconds float64
	err := f.pool.QueryRow(t.Context(), `SELECT s.revision,u.paid_calls,u.speech_seconds FROM sessions s JOIN owner_usage u USING(uid)`).
		Scan(&revision, &calls, &seconds)
	if err != nil || vendor.sends != 1 || revision != 1 || calls != 1 || seconds != 6 || !strings.Contains(string(row.Result), "word") || f.deletes.Load() != 1 {
		t.Fatalf("published: sends %d revision %d calls %d seconds %v deletes %d: %s %v",
			vendor.sends, revision, calls, seconds, f.deletes.Load(), row.Result, err)
	}
}

func TestHandoverBelowSpeechFloorCompletesWithoutWords(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	report := f.claimGPU(new(0.9))
	receipt, err := f.gpu.Settle(t.Context(), report)
	// The GPU worker accepts only retry, quarantine or dead_letter for a failure report.
	if err != nil || !receipt.Changed || receipt.Disposition != rules.ComputeDeadLetter {
		t.Fatalf("receipt: %+v %v", receipt, err)
	}
	row := f.want(session.Complete, session.GPU)
	if row.Result != nil || row.SpeechSeconds != 0 || f.deletes.Load() != 1 || f.vendor(session.Modulate, &countingVendor{}) {
		t.Fatalf("floor completion: %+v, %d deletes", row, f.deletes.Load())
	}
	if _, err := f.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
		t.Fatalf("stale report: %v", err)
	}
	f.want(session.Complete, session.GPU)
}

func TestHandoverAfterLastAttemptAndAuthorizedRelease(t *testing.T) {
	for name, action := range map[string]rules.ComputeAction{"attempts": rules.ComputeFail, "release": rules.ComputeRelease} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			if action == rules.ComputeFail {
				// An ordinary failure with attempts left still retries on the GPU.
				report := f.claimGPU(nil)
				report.Evidence = rules.ComputeEvidence{}
				if _, err := f.gpu.Settle(t.Context(), report); err != nil {
					t.Fatal(err)
				}
				f.want(session.Pending, session.GPU)
				f.exec("UPDATE session_chunks SET ready_at=now(),attempts=2")
			}
			report := f.claimGPU(nil)
			report.Action, report.Evidence = action, rules.ComputeEvidence{}
			if _, err := f.gpu.Settle(t.Context(), report); err != nil {
				t.Fatal(err)
			}
			f.want(session.Pending, session.Modulate)
		})
	}
}

func TestHandoverRefusedForDeletedOrPrivacyRefused(t *testing.T) {
	for name, refuse := range map[string]func(*handoverFixture){
		"deleted": func(f *handoverFixture) { f.exec("UPDATE sessions SET deleted_at=now()") },
		"refused": func(f *handoverFixture) {
			err := f.privacy.Apply(f.t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true})
			if err != nil {
				f.t.Fatal(err)
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			report := f.claimGPU(new(6.0))
			refuse(f)
			if _, err := f.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
				t.Fatalf("report: %v", err)
			}
			vendor := &countingVendor{words: heardWords()}
			if f.vendor(session.Modulate, vendor) || vendor.sends != 0 {
				t.Fatal("refused audio reached a vendor")
			}
		})
	}
}

// A deletion that is queued but not yet applied already keeps the audio from every vendor.
func TestHandoverStopsAtAQueuedDeletion(t *testing.T) {
	const purge = "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions"
	t.Run("before the GPU report", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.admit()
		report := f.claimGPU(new(6.0))
		f.exec(purge)
		if _, err := f.gpu.Settle(t.Context(), report); err != nil {
			t.Fatal(err)
		}
		f.want(session.Failed, session.GPU)
		if f.deletes.Load() != 1 {
			t.Fatalf("staged audio kept: %d deletes", f.deletes.Load())
		}
	})
	t.Run("before the vendor send", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.admit()
		f.failGPU(new(6.0))
		f.exec(purge)
		vendor := &countingVendor{words: heardWords()}
		f.vendor(session.Modulate, vendor)
		if vendor.sends != 0 {
			t.Fatal("deleted audio reached a vendor")
		}
	})
	t.Run("before Soniox", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.admit()
		f.failGPU(new(6.0))
		vendor := &countingVendor{}
		f.vendor(session.Modulate, vendor)
		f.exec(purge)
		f.vendor(session.Soniox, vendor)
		if vendor.sends != 1 {
			t.Fatalf("sends = %d after the deletion", vendor.sends)
		}
	})
}

func TestHandoverEmptyRepliesGetOneSonioxThenComplete(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	vendor := &countingVendor{}
	f.vendor(session.Modulate, vendor)
	f.want(session.Pending, session.Soniox)
	if f.deletes.Load() != 0 {
		t.Fatal("audio deleted before the last vendor")
	}
	f.vendor(session.Soniox, vendor)
	row := f.want(session.Complete, session.Soniox)
	if vendor.sends != 2 || row.Result != nil || f.deletes.Load() != 1 || !strings.Contains(string(row.Metadata), "speech_detected_no_text") {
		t.Fatalf("both empty: sends %d deletes %d %s", vendor.sends, f.deletes.Load(), row.Metadata)
	}
	if f.vendor(session.Modulate, vendor) || f.vendor(session.Soniox, vendor) {
		t.Fatal("completed chunk claimed again")
	}
}

// A free Modulate refusal goes on to Soniox; one that may have been billed never does.
func TestHandoverModulateRefusal(t *testing.T) {
	for name, paid := range map[string]bool{"unbilled": false, "maybe billed": true} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			f.failGPU(new(6.0))
			leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim: %v %v", leases, err)
			}
			var refusal sessionVendor = refusingVendor{}
			if !paid {
				// A real client with an unusable input refuses before any send.
				refusal = &speech.Modulate{}
			}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), leases[0], refusal); err == nil {
				t.Fatal("refusal hidden")
			}
			if paid {
				f.want(session.Failed, session.Modulate)
				return
			}
			f.want(session.Pending, session.Soniox)
			f.vendor(session.Soniox, &countingVendor{words: heardWords()})
			f.want(session.Complete, session.Soniox)
			var calls int
			if err := f.pool.QueryRow(t.Context(), "SELECT paid_calls FROM owner_usage").Scan(&calls); err != nil || calls != 1 {
				t.Fatalf("paid calls = %d, %v", calls, err)
			}
		})
	}
}

type refusingVendor struct{}

func (refusingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, errors.New("lost reply")
}

func TestHandoverSendsOncePerVendorAcrossRestartsAndExpiry(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	vendor := &countingVendor{}
	// A worker that dies before its grant costs an attempt, never a send.
	if leases, err := f.gpu.claimVendor(t.Context(), session.Modulate); err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.exec("UPDATE session_chunks SET lease_until=now()")
	f.vendor(session.Modulate, vendor)
	f.want(session.Pending, session.Soniox)
	// A worker that dies after its grant may have sent: never send again.
	leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.tenant(func(a queue.Admitting) error {
		granted, err := f.gpu.store.Authorize(t.Context(), a, handoverKey(), leases[0].Reservation())
		if !granted {
			t.Fatal("vendor grant refused")
		}
		return err
	})
	f.exec("UPDATE session_chunks SET lease_until=now()")
	if err := f.gpu.store.ExpireAuthorized(t.Context()); err != nil {
		t.Fatal(err)
	}
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		if f.vendor(route, vendor) {
			t.Fatalf("claimed again on %s", route)
		}
	}
	f.want(session.Failed, session.Soniox)
	if vendor.sends != 1 {
		t.Fatalf("sends = %d", vendor.sends)
	}
}

func TestHandoverHeldOwnerWaitsUnlessBYOK(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	f.exec("UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'")
	if f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
		t.Fatal("held owner reached a vendor")
	}
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"funding":"byok"}'`)
	if !f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
		t.Fatal("BYOK owner held")
	}
}

func TestHandoverKillSwitchRestoresFailure(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.failGPU(new(6.0))
	f.want(session.Failed, session.GPU)
	if f.deletes.Load() != 1 || f.vendor(session.Modulate, &countingVendor{}) || f.reupload(&restagedObjects{}).Inserted {
		t.Fatalf("kill switch: %d deletes", f.deletes.Load())
	}
	f.want(session.Failed, session.GPU)
}

// Turning the switch off stops new handovers; one already made still gets both vendors.
func TestHandoverKillSwitchFinishesMovedChunks(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	f.gpu.store.SecondTranscriber = false
	f.vendor(session.Modulate, &countingVendor{})
	f.want(session.Pending, session.Soniox)
	f.vendor(session.Soniox, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Soniox)
}

// reupload sends the same audio again through intake, on the GPU route as the phone's retry is routed.
func (f *handoverFixture) reupload(objects *restagedObjects) session.UploadReceipt {
	f.t.Helper()
	intake := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: objects}
	receipt, err := intake.AdmitUpload(f.t.Context(), "owner", []session.Audio{{Bytes: []byte("clip"),
		CaptureStart: handoverKeyStart, Duration: 10, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":1}`)}},
		session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		f.t.Fatal(err)
	}
	return receipt
}

func TestReuploadReopensAGPUFailedChunk(t *testing.T) {
	f := newHandoverFixture(t)
	// A row the old worker failed: no words, its audio deleted, its session discarded as empty.
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.failGPU(new(6.0))
	f.exec("UPDATE sessions SET empty_at=now(),initialize_started_at=now()")
	f.gpu.store.SecondTranscriber = true
	handle := handoverKey().UploadID()
	withheld := func() bool {
		var out bool
		f.tenant(func(a queue.Admitting) error {
			var err error
			out, err = f.gpu.store.ReopenableUpload(t.Context(), a, handle)
			return err
		})
		return out
	}
	if !withheld() {
		t.Fatal("failed receipt still offered")
	}
	objects := &restagedObjects{}
	receipt := f.reupload(objects)
	row := f.want(session.Pending, session.Modulate)
	var discarded bool
	if err := f.pool.QueryRow(t.Context(), "SELECT empty_at IS NOT NULL OR initialize_started_at IS NOT NULL FROM sessions").Scan(&discarded); err != nil {
		t.Fatal(err)
	}
	if !receipt.Inserted || receipt.Handle != handle || row.Object.Generation != 8 || discarded || withheld() {
		t.Fatalf("reopen: %+v %+v discarded %t", receipt, row.Object, discarded)
	}
	vendor := &countingVendor{words: heardWords()}
	f.vendor(session.Modulate, vendor)
	f.want(session.Complete, session.Modulate)
	// A handed-over chunk is never reopened, so a third upload sends nothing.
	if f.reupload(objects).Inserted || objects.staged != 1 || vendor.sends != 1 {
		t.Fatalf("completed chunk reopened: staged %d", objects.staged)
	}
}

func TestReuploadKeepsOtherFailuresClosed(t *testing.T) {
	for name, fail := range map[string]string{
		"cancelled": "UPDATE sessions SET deleted_at=now()",
		"erased":    "UPDATE session_chunks SET settled_at=now(),paid=true",
		"allowance": "UPDATE session_chunks SET settled_at=now()",
		"vendor":    `UPDATE session_chunks SET route='modulate',settled_at=now(),metadata='{"gpu_handover":[{"start":0,"end":6}]}'`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.gpu.store.SecondTranscriber = false
			f.admit()
			f.failGPU(new(6.0))
			f.gpu.store.SecondTranscriber = true
			f.exec(fail)
			objects := &restagedObjects{}
			if f.reupload(objects).Inserted || objects.staged != 0 {
				t.Fatalf("reopened after %s: staged %d", name, objects.staged)
			}
			var state string
			if err := f.pool.QueryRow(t.Context(), "SELECT state FROM session_chunks").Scan(&state); err != nil || state != "failed" {
				t.Fatalf("state %s %v", state, err)
			}
		})
	}
}

func TestHandoverSwitchParsesClosedValues(t *testing.T) {
	env := preflightFullEnv()
	for raw, want := range map[string]bool{"on": true, "off": false} {
		env["GO_BATCH_GPU_SECOND_TRANSCRIBER"] = raw
		var cfg sessionConfig
		if err := cfg.read(envLookup(env)); err != nil || cfg.secondTranscriber != want {
			t.Fatalf("%q: %t %v", raw, cfg.secondTranscriber, err)
		}
	}
	delete(env, "GO_BATCH_GPU_SECOND_TRANSCRIBER")
	var cfg sessionConfig
	if err := cfg.read(envLookup(env)); err != nil || !cfg.secondTranscriber {
		t.Fatalf("unset must be on: %t %v", cfg.secondTranscriber, err)
	}
	env["GO_BATCH_GPU_SECOND_TRANSCRIBER"] = "false"
	if err := cfg.read(envLookup(env)); err == nil {
		t.Fatal("accepted false")
	}
}
