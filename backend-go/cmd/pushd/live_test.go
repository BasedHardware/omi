package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/coder/websocket"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// liveFakes stand in for every live adapter and count each call.
type liveFakes struct {
	rec        *recorder
	ownerErr   error
	owners     atomic.Int64
	developers atomic.Int64
	commits    atomic.Int64
}

func (f *liveFakes) Owner(context.Context, string) (pushdowner.Owner, error) {
	f.owners.Add(1)
	return pushdowner.Owner{PrivateCloudSync: true, Encrypted: true}, f.ownerErr
}

func (f *liveFakes) Developer(context.Context, string) (developer, error) {
	f.developers.Add(1)
	one := 1
	return developer{webhookSeconds: &one, audioApps: true}, nil
}

func (f *liveFakes) Commit(context.Context, string, bool, pushd.Window) (pushd.Receipt, error) {
	f.commits.Add(1)
	return pushd.Receipt{}, nil
}

func (f *liveFakes) adapters() liveAdapters {
	s := f.rec.sinks()
	return liveAdapters{
		owner: f, developer: f, custody: f, transcripts: s.transcripts, audio: s.audio,
		finalizer: s.finalizer, speaker: s.speaker,
	}
}

func (f *liveFakes) calls() int64 {
	transcripts, audio, finalized, learned := f.rec.snapshot()
	return int64(transcripts[sinkIntegrations]+transcripts[sinkTranscriptWebhook]+audio+finalized+learned) +
		f.owners.Load() + f.developers.Load() + f.commits.Load()
}

// driveSession sends every kind of frame a private-cloud socket carries and waits until the
// session, its queues and its finalization are done.
func driveSession(t *testing.T, h *harness) {
	t.Helper()
	ws := h.dial(t, "uid=u&sample_rate=16000&audio_custody=1")
	send(t, ws, frameOf(pushd.OpConversationID, "conv"))
	send(t, ws, frameOf(pushd.OpTranscript, `{"segments":[{"text":"a"}]}`))
	for i := range 3 {
		send(t, ws, audioFrame(float64(i), make([]byte, 32000)))
	}
	send(t, ws, frameOf(pushd.OpSpeakerSample, `{"person_id":"p","conversation_id":"conv","segment_ids":["s"]}`))
	send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"conv","language":"en"}`))
	if err := ws.Close(websocket.StatusNormalClosure, ""); err != nil {
		t.Fatalf("close: %v", err)
	}
	eventually(t, "session end", func() bool { return sessionCount(h.m, "success", reasonPeer) == 1 })
	eventually(t, "finalizations", func() bool { return value(h.m.inflight) == 0 })
}

func TestShadowModeNeverTouchesALiveAdapterAndLiveModeDeliversThroughThem(t *testing.T) {
	t.Parallel()
	one := 1
	shadowSettings := pushd.Settings{WebhookSeconds: &one, AudioApps: true, PrivateCloudSync: true}

	shadowFakes := &liveFakes{rec: newRecorder(pushd.Settings{})}
	s, missing := sinksFor(modeShadow, shadowSettings, shadowFakes.adapters())
	if missing != nil || s.custody != nil {
		t.Fatalf("shadow sinks: missing=%v custody=%v", missing, s.custody)
	}
	shadow := startHarness(t, testConfig(), s)
	driveSession(t, shadow)
	if got := value(shadow.m.dispatch.WithLabelValues(sinkTranscriptWebhook, "ok")); got != 1 {
		t.Fatalf("the shadow session did not run its consumers: %v transcript dispatches", got)
	}
	if calls := shadowFakes.calls(); calls != 0 {
		t.Fatalf("shadow mode reached a live adapter %d times", calls)
	}

	liveFakes := &liveFakes{rec: newRecorder(pushd.Settings{})}
	s, missing = sinksFor(modeLive, shadowSettings, liveFakes.adapters())
	if len(missing) != 0 {
		t.Fatalf("every port has a fake, yet missing = %v", missing)
	}
	live := startHarness(t, testConfig(), s)
	driveSession(t, live)
	eventually(t, "live deliveries", func() bool {
		transcripts, audio, finalized, learned := liveFakes.rec.snapshot()
		return transcripts[sinkIntegrations] == 1 && transcripts[sinkTranscriptWebhook] == 1 &&
			audio == 3 && finalized == 1 && learned == 1
	})
	if liveFakes.owners.Load() != 1 || liveFakes.developers.Load() != 1 {
		t.Fatalf("settings must be read once per socket: owner=%d developer=%d",
			liveFakes.owners.Load(), liveFakes.developers.Load())
	}
}

func TestLiveModeRefusesToStartUntilEveryPortHasAnAdapter(t *testing.T) {
	t.Parallel()
	fakes := &liveFakes{rec: newRecorder(pushd.Settings{})}
	// What openLive builds today: the Firestore owner settings and the GCS custody writer.
	_, missing := liveSinks(liveAdapters{owner: fakes, custody: fakes})
	want := []string{
		sinkAudioApp, sinkAudioWebhook, "developer_settings", sinkFinalization, sinkIntegrations,
		sinkSpeakerLearning, sinkTranscriptWebhook,
	}
	slices.Sort(want)
	if !slices.Equal(missing, want) {
		t.Fatalf("missing = %v, want %v", missing, want)
	}
	if _, missing = liveSinks(liveAdapters{}); !slices.Contains(missing, "owner_settings") ||
		!slices.Contains(missing, "private_cloud_custody") {
		t.Fatalf("missing = %v", missing)
	}
	if _, _, err := buildSinks(t.Context(), config{mode: modeShadow}); err != nil {
		t.Fatalf("shadow mode needs no adapters: %v", err)
	}
}

func TestADeletingOwnerIsClosedWithPolicyBeforeAnyDispatch(t *testing.T) {
	t.Parallel()
	fakes := &liveFakes{rec: newRecorder(pushd.Settings{}), ownerErr: docstore.ErrOwnerDeleting}
	s, _ := sinksFor(modeLive, pushd.Settings{}, fakes.adapters())
	h := startHarness(t, testConfig(), s)
	ws := h.dial(t, "uid=u")
	_, code := readUntilClose(t, ws)
	if code != websocket.StatusPolicyViolation {
		t.Fatalf("close code = %d, want 1008", code)
	}
	eventually(t, "session count", func() bool { return sessionCount(h.m, "cancelled", reasonOwnerDeleting) == 1 })
	if fakes.developers.Load() != 0 || fakes.commits.Load() != 0 || fakes.calls() != 1 {
		t.Fatalf("a deleting owner reached %d adapters beyond the owner read", fakes.calls()-1)
	}
}

// storageProbe counts every request that reaches storage and fails each one.
func storageProbe(t *testing.T) (*gcs.ObjectsService, *atomic.Int64) {
	t.Helper()
	var requests atomic.Int64
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return client.Objects, &requests
}

// TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage wires the two real adapters as live
// mode does, against the Firestore emulator.
func TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	owner := pushdowner.Store{Docs: bench.Store, Clock: clock.System{}}
	objects, requests := storageProbe(t)
	writer := pushdcustody.Writer{
		Objects: objects, Bucket: "private", Codec: crypt.New("0123456789abcdef0123456789abcdef"), Fence: owner,
	}
	pcm := make([]byte, 3200)
	frame, err := pushd.NewCustodyFrame(0, 0, pcm, 1733800000, false)
	if err != nil {
		t.Fatal(err)
	}
	win := pushd.Window{
		ConversationID: "conv", Start: 1733800000, SampleRate: 16000, SourceRoot: "root",
		Frames: []pushd.CustodyFrame{frame}, PCM: pcm,
	}
	bench.Mark(t, "gone", map[string]any{"wipe_status": "pending_deletion"})
	var wg sync.WaitGroup
	for range 4 {
		wg.Go(func() {
			if _, commitErr := writer.Commit(t.Context(), "gone", true, win); !errors.Is(commitErr, docstore.ErrOwnerDeleting) {
				t.Errorf("Commit() for a deleting owner = %v", commitErr)
			}
		})
	}
	wg.Wait()
	if requests.Load() != 0 {
		t.Fatalf("a deleting owner reached storage %d times", requests.Load())
	}
	if _, keptErr := writer.Commit(t.Context(), "kept", true, win); !errors.Is(keptErr, pushdcustody.ErrStorage) || requests.Load() == 0 {
		t.Fatalf("an allowed owner must reach storage: err=%v requests=%d", keptErr, requests.Load())
	}
}
