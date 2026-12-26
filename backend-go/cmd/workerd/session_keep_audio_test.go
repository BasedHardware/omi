package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// keptBucket is a storage endpoint whose objects outlive the chunk that staged them.
type keptBucket struct {
	mu      sync.Mutex
	objects map[string]string
	down    bool
	barred  bool
}

func (b *keptBucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	b.mu.Lock()
	defer b.mu.Unlock()
	_, name, one := strings.Cut(r.URL.Path, "/o/")
	switch {
	case b.down:
		http.Error(w, "unavailable", http.StatusServiceUnavailable)
	case !one:
		var items []map[string]string
		for object := range b.objects {
			if strings.HasPrefix(object, r.URL.Query().Get("prefix")) {
				items = append(items, map[string]string{"name": object, "generation": "7"})
			}
		}
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(map[string]any{"items": items}); err != nil {
			panic(err)
		}
	case b.objects[name] == "":
		http.NotFound(w, r)
	case r.Method == http.MethodDelete:
		delete(b.objects, name)
		w.WriteHeader(http.StatusNoContent)
	case r.Method == http.MethodGet && r.URL.Query().Get("alt") != "media":
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(map[string]any{"generation": "7", "eventBasedHold": b.barred}); err != nil {
			panic(err)
		}
	case r.Method == http.MethodGet:
		if _, err := io.WriteString(w, b.objects[name]); err != nil {
			panic(err)
		}
	default:
		w.WriteHeader(http.StatusMethodNotAllowed)
	}
}

func (b *keptBucket) put(name, sealed string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.objects[name] = sealed
}

func (b *keptBucket) names() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	var out []string
	for name := range b.objects {
		out = append(out, name)
	}
	return strings.Join(out, " ")
}

type keptAudio struct {
	*handoverFixture
	bucket *keptBucket
	prefix string
	codec  crypt.Codec
}

// newKeptAudio admits one GPU chunk whose audio is really in the bucket.
func newKeptAudio(t *testing.T, keep bool) keptAudio {
	t.Helper()
	f := newHandoverFixture(t)
	f.gpu.store.KeepStagedAudio = keep
	bucket := &keptBucket{objects: map[string]string{}}
	server := httptest.NewServer(bucket)
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	codec := crypt.New(strings.Repeat("a", 32))
	f.gpu.objects = batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: codec}
	uri := strings.Replace(handoverURI("owner", handoverKey()), "/test/", "/batch_pipeline_dev/", 1)
	k := keptAudio{f, bucket, strings.TrimSuffix(strings.TrimPrefix(uri, "gs://fixture/"), "audio"), codec}
	k.seal("audio", "audio", "clip")
	f.tenant(func(a queue.Admitting) error {
		_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: handoverKey(),
			CaptureStart: handoverKeyStart, CaptureEnd: handoverKeyStart + 10, State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: uri, Generation: 7}, Metadata: json.RawMessage(`{"engine_epoch":1}`)})
		return err
	})
	return k
}

func (k keptAudio) seal(name, kind, body string) {
	k.t.Helper()
	sealed, err := k.codec.Seal("owner", []byte(kind+":"+string(handoverKey())+":"+body))
	if err != nil {
		k.t.Fatal(err)
	}
	k.bucket.put(k.prefix+name, sealed)
}

// completeGPU settles the chunk as a GPU success, with its result object staged.
func (k keptAudio) completeGPU() {
	k.t.Helper()
	report := k.claimGPU(nil)
	report.Action, report.Evidence = rules.ComputeComplete, rules.ComputeEvidence{}
	report.Lease.JobKey = "job"
	name := "results/" + strings.Repeat("0", 32)
	k.seal(name, "result", `{"audio_seconds":10,"speech_seconds":1,"words":[{"word":"word","timestamp":[0.1,0.5]}]}`)
	report.Result = &batch.ResultReceipt{Operation: queue.OperationID("job", "session-transcribe"), Outcome: rules.Success,
		Object: batch.ObjectRef{URI: "gs://fixture/" + k.prefix + name, Generation: 7}}
	receipt, err := k.gpu.Settle(k.t.Context(), report)
	if err != nil || receipt.Disposition != rules.ComputeReady {
		k.t.Fatalf("GPU completion: %+v %v", receipt, err)
	}
	k.want(session.Complete, session.GPU)
}

func (k keptAudio) purge() {
	k.t.Helper()
	purger := sessionPurger{store: k.privacy, objects: k.gpu.objects, gate: noHold, purgeMetrics: newPurgeMetrics(prometheus.NewRegistry())}
	if err := purger.pass(k.t.Context()); err != nil {
		k.t.Fatal(err)
	}
}

func TestSettledChunkKeepsStagedAudioUntilPurged(t *testing.T) {
	settlements := map[string]struct {
		settle func(keptAudio)
		state  session.State
		route  session.Route
	}{
		"gpu": {keptAudio.completeGPU, session.Complete, session.GPU},
		"gpu failure": {func(k keptAudio) {
			k.gpu.store.SecondTranscriber = false
			k.failGPU(new(6.0))
		}, session.Failed, session.GPU},
		"below speech floor": {func(k keptAudio) { k.failGPU(new(.9)) }, session.Complete, session.GPU},
		"vendor": {func(k keptAudio) {
			k.failGPU(new(6.0))
			k.vendor(session.Modulate, &countingVendor{words: heardWords()})
		}, session.Complete, session.Modulate},
		"vendors heard nothing": {func(k keptAudio) {
			k.failGPU(new(6.0))
			k.vendor(session.Modulate, &countingVendor{words: []speech.Utterance{}})
			k.vendor(session.Soniox, &countingVendor{})
		}, session.Complete, session.Soniox},
	}
	for name, tc := range settlements {
		t.Run(name, func(t *testing.T) {
			k := newKeptAudio(t, true)
			tc.settle(k)
			row := k.want(tc.state, tc.route)
			// A result object is spent at settlement. Only the source stays.
			if got := k.bucket.names(); got != k.prefix+"audio" {
				t.Fatalf("objects after settlement: %q", got)
			}
			k.tenant(func(a queue.Admitting) error {
				audio, err := k.gpu.objects.Open(t.Context(), a, row.Key, row.Object)
				if err != nil || string(audio) != "clip" {
					t.Fatalf("kept reference does not open: %q %v", audio, err)
				}
				return nil
			})
			// With nothing to delete, purge passes leave settled audio alone.
			k.purge()
			if got := k.bucket.names(); got != k.prefix+"audio" {
				t.Fatalf("idle purge removed settled audio: %q", got)
			}
		})
		t.Run(name+" switched off", func(t *testing.T) {
			k := newKeptAudio(t, false)
			tc.settle(k)
			if got := k.bucket.names(); got != "" {
				t.Fatalf("switch off kept %q", got)
			}
		})
	}
	purges := map[string]func(keptAudio) error{
		"conversation": func(k keptAudio) error {
			var id string
			if err := k.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions").Scan(&id); err != nil {
				return err
			}
			// A published session is deleted by its conversation ID.
			k.exec("UPDATE sessions SET conversation_id='conversation-'||session_id,flushed=revision,dirty_since=NULL,summary_at=now()")
			return k.privacy.EnqueueConversation(t.Context(), "owner", "conversation-"+id)
		},
		"account": func(k keptAudio) error {
			return k.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, Deleting: true})
		},
		"cloud sync off": func(k keptAudio) error {
			return k.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), PurgeStaging: true})
		},
		"end-to-end encryption": func(k keptAudio) error {
			return k.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true})
		},
	}
	for name, remove := range purges {
		t.Run(name+" purge", func(t *testing.T) {
			k := newKeptAudio(t, true)
			other := strings.Replace(k.prefix, string(handoverKey()), strings.Repeat("0", 64), 1) + "audio"
			stranger := fmt.Sprintf("batch-pipeline/batch_pipeline_dev/session-staging/owners/%064d/%s/audio", 0, handoverKey())
			k.bucket.put(stranger, "x")
			if name != "account" {
				k.bucket.put(other, "x")
			}
			k.completeGPU()
			if err := remove(k); err != nil {
				t.Fatal(err)
			}
			k.purge()
			got := k.bucket.names()
			if strings.Contains(got, k.prefix) || !strings.Contains(got, stranger) || strings.Contains(got, other) != (name != "account") {
				t.Fatalf("objects after purge: %q", got)
			}
		})
	}
}

// A reply recovered from its receipt settles without the worker that sent it.
func TestReplayedReceiptKeepsStagedAudio(t *testing.T) {
	for _, keep := range []bool{true, false} {
		t.Run(fmt.Sprintf("keep %t", keep), func(t *testing.T) {
			k := newKeptAudio(t, keep)
			k.replayReceipt(func() {})
			row := k.want(session.Complete, session.Modulate)
			if kept := k.bucket.names() != ""; kept != keep || (row.Object.URI != "") != keep {
				t.Fatalf("kept %t with reference %q", kept, row.Object.URI)
			}
		})
	}
}

// replayReceipt runs lost between recording the vendor's reply and recovering it.
func (k keptAudio) replayReceipt(lost func()) {
	k.t.Helper()
	k.failGPU(new(6.0))
	leases, err := k.gpu.claimVendor(k.t.Context(), session.Modulate)
	if err != nil || len(leases) != 1 {
		k.t.Fatalf("claim: %v %v", leases, err)
	}
	k.tenant(func(a queue.Admitting) error {
		token := leases[0].Reservation()
		if granted, authErr := k.gpu.store.Authorize(k.t.Context(), a, handoverKey(), token); authErr != nil || !granted {
			k.t.Fatalf("authorize: %t %v", granted, authErr)
		}
		return k.gpu.store.RecordVendorReceipt(k.t.Context(), a, handoverKey(), token,
			session.Result{Paid: true, SpeechSeconds: 6, Payload: []byte(`{"words":[]}`)})
	})
	lost()
	if replayed, err := k.gpu.store.ReplayVendorReceipt(k.t.Context(), session.Modulate); err != nil || !replayed {
		k.t.Fatalf("replay: %t %v", replayed, err)
	}
	k.purge()
}

// A receipt can be recovered after its journal was revoked.
func TestReplayedReceiptOfRevokedJournalLosesStagedAudio(t *testing.T) {
	db := docstoretest.Open(t)
	root := db.Raw.Doc("pendant_journal_prod/" + session.OwnerKey("owner"))
	for state, kept := range map[string]bool{"open": true, "erasing": false} {
		t.Run(state, func(t *testing.T) {
			k := newKeptAudio(t, true)
			k.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.System{}}
			if _, err := root.Set(t.Context(), map[string]any{"generation": 0, "state": "open"}); err != nil {
				t.Fatal(err)
			}
			k.exec(`UPDATE session_chunks SET metadata=metadata||'{"journal_generation":0}'`)
			// A revoked journal cannot be claimed, so the revocation follows the paid reply.
			k.replayReceipt(func() {
				if _, err := root.Set(t.Context(), map[string]any{"generation": 0, "state": state}); err != nil {
					t.Fatal(err)
				}
			})
			row := k.want(session.Complete, session.Modulate)
			if (k.bucket.names() != "") != kept || (row.Object.URI != "") != kept {
				t.Fatalf("objects %q with reference %q, want kept %t", k.bucket.names(), row.Object.URI, kept)
			}
		})
	}
}

// The purge keeps the receipt, so an upload repeated after the owner restores
// sync is answered from it and is not transcribed again.
func TestPurgedCompletedChunkReplaysAsReceipt(t *testing.T) {
	k := newKeptAudio(t, true)
	k.completeGPU()
	for i, refused := range []bool{true, false} {
		if err := k.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234+int64(i), 0),
			Refused: refused, PurgeStaging: refused}); err != nil {
			t.Fatal(err)
		}
		k.purge()
	}
	prior := k.want(session.Complete, session.GPU)
	if prior.Object != (session.ObjectRef{}) || k.bucket.names() != "" {
		t.Fatalf("purge left %+v", prior.Object)
	}
	k.tenant(func(a queue.Admitting) error {
		row, inserted, err := k.gpu.store.Admit(t.Context(), a, prior)
		if err != nil || inserted || row.State != session.Complete {
			t.Fatalf("replay = %+v %t %v", row, inserted, err)
		}
		return nil
	})
	k.want(session.Complete, session.GPU)
	if k.bucket.names() != "" {
		t.Fatal("a replay staged audio again")
	}
}

// A journal revoked while its chunk was out for transcription loses the audio at settlement.
func TestRevokedJournalLosesStagedAudioAtSettlement(t *testing.T) {
	db := docstoretest.Open(t)
	root := db.Raw.Doc("pendant_journal_prod/" + session.OwnerKey("owner"))
	for state, kept := range map[string]bool{"open": true, "erasing": false} {
		t.Run(state, func(t *testing.T) {
			k := newKeptAudio(t, true)
			k.gpu.store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.System{}}
			if _, err := root.Set(t.Context(), map[string]any{"generation": 0, "state": state}); err != nil {
				t.Fatal(err)
			}
			row := k.want(session.Pending, session.GPU)
			row.Metadata = json.RawMessage(`{"journal_generation":0}`)
			k.tenant(func(a queue.Admitting) error { return k.gpu.releaseStaged(t.Context(), a, row) })
			if (k.bucket.names() != "") != kept {
				t.Fatalf("kept = %t, want %t", !kept, kept)
			}
		})
	}
}

func TestKeepStagedAudioSwitchParsesClosedValues(t *testing.T) {
	env := preflightFullEnv()
	for raw, want := range map[string]bool{"": true, "on": true, "off": false} {
		env["GO_BATCH_KEEP_STAGED_AUDIO"] = raw
		var cfg sessionConfig
		if err := cfg.read(envLookup(env)); err != nil || cfg.keepStagedAudio != want {
			t.Fatalf("%q: %t %v", raw, cfg.keepStagedAudio, err)
		}
	}
	env["GO_BATCH_KEEP_STAGED_AUDIO"] = "false"
	if err := new(sessionConfig).read(envLookup(env)); err == nil {
		t.Fatal("accepted a value outside on and off")
	}
}
