package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionGPURecovery(t *testing.T) {
	for _, tc := range []struct {
		name            string
		reupload, empty bool
		attempts        int
	}{
		{"modulate", false, false, 1},
		{"retry old failure then soniox", true, true, 1},
		{"exhausted GPU", false, true, 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, maxAttempts: 3}
			deletes := seedVendorWork(t, &gpu, nil)
			intake := session.Intake{Store: store, Queue: q, Objects: gpu.objects}
			const uid = "owner"
			key := session.Key(uid, 100, sha256.Sum256([]byte("clip")))
			input := []session.Audio{{Bytes: []byte("clip"), CaptureStart: 100, Duration: 1020, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":1}`)}}
			details := session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: 1, ContentID: string(key), Keys: []session.IdempotencyKey{key}}
			upload := func() session.UploadReceipt {
				t.Helper()
				r, err := intake.AdmitUpload(ctx, uid, input, details)
				if err != nil || len(r.Chunks) != 1 {
					t.Fatalf("upload: %+v %v", r, err)
				}
				return r
			}
			original := upload()
			if tc.reupload {
				// Before recovery, FailGPU cleared the reservation and removed the object.
				if _, err := pool.Exec(ctx, `UPDATE session_chunks SET state='failed',attempts=3,object_generation=7`); err != nil {
					t.Fatal(err)
				}
				if _, err := pool.Exec(ctx, `UPDATE sessions SET empty_at=now(),initialize_started_at=now()`); err != nil {
					t.Fatal(err)
				}
				if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
					handle, err := store.ExternalUpload(ctx, sc.Admitting(), details.ContentID, 1)
					if handle != "" {
						t.Error("receipt suppressed the new upload")
					}
					return err
				}); err != nil {
					t.Fatal(err)
				}
				retried := upload()
				row := retried.Chunks[0]
				if retried.Handle != original.Handle || row.SessionID != original.Chunks[0].SessionID || row.State != session.Pending || row.Object.Generation != 8 {
					t.Fatalf("retry: %+v", retried)
				}
			}
			if tc.attempts > 1 {
				if _, err := pool.Exec(ctx, "UPDATE session_chunks SET attempts=$1", tc.attempts-1); err != nil {
					t.Fatal(err)
				}
			}
			leases, claimErr := store.Claim(ctx, session.GPU, 1, 7200, time.Minute)
			if claimErr != nil || len(leases) != 1 {
				t.Fatalf("claim: %v %v", leases, claimErr)
			}
			held := leases[0]
			lease := batch.ExternalLease{Key: batch.UnitKey{OwnerID: uid, SegmentID: string(key)}, Token: held.Token}
			if grant, err := gpu.Authorize(ctx, lease); err != nil || !grant.Allowed {
				t.Fatalf("grant: %+v %v", grant, err)
			}
			ev := rules.ComputeEvidence{SpeechSeconds: new(3.5), VAD: &rules.VADReceipt{Version: 1, State: "measured", SampleRateHz: 16000, CaptureSamples: 1020 * 16000, SpeechSamples: 56000, InputURISHA256: fmt.Sprintf("%x", sha256.Sum256([]byte(held.Chunk.Object.URI)))}}
			invalid := *ev.VAD
			invalid.InputURISHA256 = string(key)
			bad := batch.Settlement{Lease: lease, Action: rules.ComputeFail, Evidence: rules.ComputeEvidence{Quarantine: true, SpeechSeconds: ev.SpeechSeconds, VAD: &invalid}}
			if _, err := gpu.Settle(ctx, bad); !errors.Is(err, session.ErrInvalid) {
				t.Fatalf("unbound receipt: %v", err)
			}
			if tc.attempts == 1 {
				ev.WorkerFailure = []byte(`{"stage":"assemble_words","reason":"empty_asr"}`)
			}
			report := batch.Settlement{Lease: lease, Action: rules.ComputeFail, Evidence: ev}
			if r, err := gpu.Settle(ctx, report); err != nil || !r.Changed || r.Disposition == rules.ComputeDeadLetter || deletes.Load() != 0 {
				t.Fatalf("handoff: %+v %v deletes=%d", r, err, deletes.Load())
			}
			if _, err := gpu.Settle(ctx, report); !errors.Is(err, session.ErrLease) {
				t.Fatalf("repeat failure: %v", err)
			}
			send := func(route session.Route, vendor sessionVendor) {
				t.Helper()
				claims, err := gpu.claimVendor(ctx, route)
				if err != nil || len(claims) != 1 || claims[0].Attempt != 1 || claims[0].Chunk.Object != held.Chunk.Object || deletes.Load() != 0 {
					t.Fatalf("vendor claim: %+v %v", claims, err)
				}
				if err := gpu.executeVendor(ctx, ctx, claims[0], vendor); err != nil {
					t.Fatal(err)
				}
			}
			route := session.Modulate
			if tc.empty {
				send(route, &refusedVendor{})
				route = session.Soniox
			}
			send(route, recoveryVendor{})
			replay := upload()
			row := replay.Chunks[0]
			if replay.Inserted || row.State != session.Complete || row.Route != route || row.SpeechSeconds != 3.5 || len(row.Result) == 0 || deletes.Load() != 1 {
				t.Fatalf("settled: %+v deletes=%d", replay, deletes.Load())
			}
			if tc.reupload {
				t.Run("publish once", func(t *testing.T) { verifyRecoveryPublication(t, gpu, row) })
			}
			var calls, revision int
			var seconds float64
			err := pool.QueryRow(ctx, `SELECT paid_calls,speech_seconds,revision FROM owner_usage JOIN sessions USING(uid) WHERE empty_at IS NULL`).Scan(&calls, &seconds, &revision)
			want := 1
			if tc.empty {
				want++
			}
			if err != nil || calls != want || revision != 1 || seconds != 3.5 {
				t.Fatalf("calls=%d revision=%d seconds=%v: %v", calls, revision, seconds, err)
			}
		})
	}
}

type recoveryVendor struct{ err error }

func (v recoveryVendor) SendReserved(_ context.Context, _ queue.Admitting, request speech.Request) (speech.Transcript, error) {
	if string(request.Audio) != "clip" {
		return speech.Transcript{}, session.ErrInvalid
	}
	if v.err != nil {
		return speech.Transcript{}, v.err
	}
	return speech.Transcript{Utterances: []speech.Utterance{{Text: "word", Start: .1, End: .5, Speaker: "SPEAKER_00"}}}, nil
}

func verifyRecoveryPublication(t *testing.T, gpu sessionGPU, row session.Chunk) {
	t.Helper()
	ctx := t.Context()
	db := docstoretest.Open(t)
	owner := db.Raw.Collection("users").Doc(row.UID)
	if _, err := owner.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(time.Minute)
	writer := batchconv.SessionWriter{Docs: db.Store, Codec: gpu.objects.Codec, Clock: clock.Fixed{T: now}}
	if err := gpu.queue.Tenant(ctx, row.UID, func(sc *queue.Scope) error {
		return sc.Subject(ctx, "session.publish", row.SessionID, func() error {
			// Initialize, flush and replay the same revision.
			for range 3 {
				if err := gpu.store.Publish(ctx, sc.Admitting(), row.SessionID, now, writer); err != nil {
					return err
				}
			}
			status, err := gpu.store.Status(ctx, sc.Admitting(), row.Key.UploadID())
			if status.Status != "completed" || status.Successful != 1 {
				t.Errorf("upload status: %+v", status)
			}
			return err
		})
	}); err != nil {
		t.Fatal(err)
	}
	doc, err := owner.Collection("conversations").Doc(row.SessionID).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(map[string]any{"base64": doc.Data()["transcript_segments"]})
	if err != nil {
		t.Fatal(err)
	}
	words, err := writer.Codec.Decode(row.UID, crypt.Transcript{Segments: raw, Compressed: true})
	var got struct {
		Text string `json:"text"`
	}
	if err != nil || len(words) != 1 || json.Unmarshal(words[0], &got) != nil || got.Text != "Word" {
		t.Fatalf("transcript: %+v %v", got, err)
	}
}

func TestSessionRecoveryStops(t *testing.T) {
	lost := errors.New("reply lost")
	for _, tc := range []struct {
		name     string
		evidence rules.ComputeEvidence
		vendor   sessionVendor
		want     session.State
		calls    int
	}{
		{"GPU retry", rules.ComputeEvidence{SpeechSeconds: new(.5)}, nil, session.Pending, 0},
		{"no speech", rules.ComputeEvidence{SpeechSeconds: new(0.0), Quarantine: true}, nil, session.Failed, 0},
		{"lost Modulate reply", rules.ComputeEvidence{SpeechSeconds: new(.5), Quarantine: true}, recoveryVendor{err: lost}, session.Failed, 1},
		{"both empty", rules.ComputeEvidence{SpeechSeconds: new(.5), Quarantine: true}, &refusedVendor{}, session.Complete, 2},
		{"unbilled refusal", rules.ComputeEvidence{SpeechSeconds: new(.5), Quarantine: true}, speech.NewReservedModulate("", nil), session.Complete, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q}
			seedVendorWork(t, &gpu, []session.Route{session.GPU})
			claims, claimErr := store.Claim(ctx, session.GPU, 1, 2, time.Minute)
			if claimErr != nil || len(claims) != 1 {
				t.Fatalf("GPU claim: %v %v", claims, claimErr)
			}
			c := claims[0].Chunk
			lease := batch.ExternalLease{Key: batch.UnitKey{OwnerID: c.UID, SegmentID: string(c.Key)}, Token: claims[0].Token}
			if grant, err := gpu.Authorize(ctx, lease); err != nil || !grant.Allowed {
				t.Fatalf("grant: %+v %v", grant, err)
			}
			if _, err := gpu.Settle(ctx, batch.Settlement{Lease: lease, Action: rules.ComputeFail, Evidence: tc.evidence}); err != nil {
				t.Fatal(err)
			}
			if tc.vendor != nil {
				first, err := gpu.claimVendor(ctx, session.Modulate)
				if err != nil || len(first) != 1 {
					t.Fatalf("Modulate: %v %v", first, err)
				}
				sendErr := gpu.executeVendor(ctx, ctx, first[0], tc.vendor)
				if tc.want == session.Failed && !errors.Is(sendErr, lost) || tc.want != session.Failed && sendErr != nil {
					t.Fatalf("send: %v", sendErr)
				}
			}
			second, secondErr := gpu.claimVendor(ctx, session.Soniox)
			if secondErr != nil || (len(second) == 1) != (tc.want == session.Complete) {
				t.Fatalf("Soniox: %v %v", second, secondErr)
			}
			if len(second) > 0 {
				var vendor sessionVendor = recoveryVendor{}
				if tc.calls == 2 {
					vendor = &refusedVendor{}
				}
				if err := gpu.executeVendor(ctx, ctx, second[0], vendor); err != nil {
					t.Fatal(err)
				}
			}
			if err := q.Tenant(ctx, c.UID, func(sc *queue.Scope) error {
				row, err := store.Lookup(ctx, sc.Admitting(), c.Key)
				if row.State != tc.want || row.RetryGPU || tc.calls == 2 && (row.SpeechSeconds != 0 || row.Result != nil) {
					t.Errorf("outcome: %+v", row)
				}
				return err
			}); err != nil {
				t.Fatal(err)
			}
			var calls int
			if err := pool.QueryRow(ctx, "SELECT COALESCE(sum(paid_calls),0) FROM owner_usage").Scan(&calls); err != nil || calls != tc.calls {
				t.Fatalf("paid calls %d: %v", calls, err)
			}
		})
	}
}
