package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/coder/websocket"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// ownerFake stands in for the Firestore owner source and the settings source behind it, and
// counts each read.
type ownerFake struct {
	err    error
	owners atomic.Int64
	inner  atomic.Int64
}

func (f *ownerFake) Owner(context.Context, string) (pushdowner.Owner, error) {
	f.owners.Add(1)
	return pushdowner.Owner{PrivateCloudSync: true, Encrypted: true}, f.err
}

func (f *ownerFake) Settings(context.Context, string) (pushd.Settings, error) {
	f.inner.Add(1)
	one := 1
	return pushd.Settings{WebhookSeconds: &one, AudioApps: true}, nil
}

func TestShadowSinksNeverWriteCustody(t *testing.T) {
	t.Parallel()
	cfg, err := readConfig(env(nil))
	if err != nil {
		t.Fatal(err)
	}
	s, closeSinks, err := openSinks(t.Context(), cfg, newMetrics())
	if err != nil {
		t.Fatal(err)
	}
	if closeErr := closeSinks(); closeErr != nil {
		t.Fatal(closeErr)
	}
	if s.custody.writer != nil || s.custody.windows != nil || s.custody.tokens != nil {
		t.Fatal("a shadow pod must have no custody writer")
	}
}

func TestFencedSettingsReadTheOwnerOnceAndTakeItsCustodySwitches(t *testing.T) {
	t.Parallel()
	f := &ownerFake{}
	got, err := fencedSettings{owner: f, inner: f}.Settings(t.Context(), "u")
	if err != nil || !got.PrivateCloudSync || !got.Encrypted || !got.AudioApps || *got.WebhookSeconds != 1 {
		t.Fatalf("settings = %+v, %v", got, err)
	}
	if f.owners.Load() != 1 || f.inner.Load() != 1 {
		t.Fatalf("settings must be read once per socket: owner=%d inner=%d", f.owners.Load(), f.inner.Load())
	}
}

func TestADeletingOwnerIsClosedWithPolicyBeforeAnyDispatch(t *testing.T) {
	t.Parallel()
	f := &ownerFake{err: docstore.ErrOwnerDeleting}
	rec := newRecorder(pushd.Settings{})
	s := rec.sinks()
	s.settings = fencedSettings{owner: f, inner: f}
	h := startHarness(t, testConfig(), s)
	ws := h.dial(t, "uid=u")
	_, code := readUntilClose(t, ws)
	if code != websocket.StatusPolicyViolation {
		t.Fatalf("close code = %d, want 1008", code)
	}
	eventually(t, "session count", func() bool { return sessionCount(h.m, "cancelled", reasonOwnerDeleting) == 1 })
	transcripts, audio, learned := rec.snapshot()
	if f.inner.Load() != 0 || len(transcripts) != 0 || audio+learned != 0 {
		t.Fatalf("a deleting owner reached settings %d times and sinks %v/%d/%d",
			f.inner.Load(), transcripts, audio, learned)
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

// TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage wires the two real adapters as
// PUSHD_CUSTODY=live does, against the Firestore emulator.
func TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	owner := pushdowner.Store{Docs: bench.Store, Clock: clock.System{}}
	objects, requests := storageProbe(t)
	writer := newCustodian(objects, adapterConfig{
		privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef",
	}, owner, newMetrics())
	pcm := make([]byte, 3200)
	frame, err := pushd.NewCustodyFrame(0, 0, pcm, 1733800000, false)
	if err != nil {
		t.Fatal(err)
	}
	win, err := pushd.Seal(pushd.Window{
		ConversationID: "conv", Start: 1733800000, SampleRate: 16000, SourceRoot: "root",
		Frames: []pushd.CustodyFrame{frame}, PCM: pcm,
	})
	if err != nil {
		t.Fatal(err)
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
