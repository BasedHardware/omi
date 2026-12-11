package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The C3 harness for custody rev 2's pre-canary measurements. Both numbers here come from
// one process with a stand-in C1 buffer; the figures that size the canary are taken again
// with the real C1 buffer on the planned pod, under the shadow load test.

// TestPrivateCloudCustodyMemoryHarness holds N private-cloud sockets, each with a full 59 s
// window of 16 kHz PCM open, while 64 closed sockets' drains are retained, and reports the
// heap per socket and the sockets one 512 Mi pod holds at 70 % (rev 2's pass line). N is
// PUSHD_CUSTODY_HARNESS_SOCKETS, 24 by default.
func TestPrivateCloudCustodyMemoryHarness(t *testing.T) {
	sockets := 24
	if v := os.Getenv("PUSHD_CUSTODY_HARNESS_SOCKETS"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 {
			t.Fatalf("PUSHD_CUSTODY_HARNESS_SOCKETS=%q", v)
		}
		sockets = n
	}
	f := newCustodyFixture()
	retainedGate := make(chan struct{})
	f.tokens.setBlock("seal", retainedGate) // closed sockets' drains stay retained
	t.Cleanup(func() { close(retainedGate) })
	h := startHarness(t, testConfig(), privateCloudSinks(f))
	for i := range maxRetainedDrains {
		ws := h.dial(t, "uid=u&sample_rate=16000")
		send(t, ws, frameOf(pushd.OpConversationID, "closed"+strconv.Itoa(i)))
		send(t, ws, audioFrame(0, seconds(1)))
		hangUp(t, ws)
	}
	eventually(t, "64 retained drains", func() bool { return value(h.m.custodyDrainsRetained) == maxRetainedDrains })
	runtime.GC()
	var before runtime.MemStats
	runtime.ReadMemStats(&before)
	window := seconds(59)
	for i := range sockets {
		ws := h.dial(t, "uid=u&sample_rate=16000")
		t.Cleanup(func() {
			if err := ws.CloseNow(); err != nil && !errors.Is(err, net.ErrClosed) {
				t.Logf("close: %v", err)
			}
		})
		send(t, ws, frameOf(pushd.OpConversationID, "open"+strconv.Itoa(i)))
		for s := range 59 {
			send(t, ws, audioFrame(float64(s), window[:32000]))
		}
	}
	eventually(t, "every window buffered", func() bool {
		return f.j.count("append:open") == 59*sockets
	})
	runtime.GC()
	var after runtime.MemStats
	runtime.ReadMemStats(&after)
	perSocket := (int64(after.HeapInuse) - int64(before.HeapInuse)) / int64(sockets)
	budget := int64(512<<20) * 7 / 10
	t.Logf("C3 harness (stand-in C1): heap %d KiB per private-cloud socket with a 59 s window open "+
		"(PCM %d KiB), 64 drains retained; a 512 Mi pod at 70%% holds about %d such sockets",
		perSocket/1024, len(window)/1024, budget/max(perSocket, 1))
	if limit := int64(len(window)) + 512<<10; perSocket > limit {
		t.Fatalf("heap per socket %d KiB exceeds the window plus 512 KiB (%d KiB)", perSocket/1024, limit/1024)
	}
}

// custodyReadsPassLine is the owner-approved C3 harness ceiling (SCA-8622): 12 Firestore
// reads per committed two-object window, measured on the emulator with the real owner fence.
const custodyReadsPassLine = 12

// TestCustodyFirestoreReadsPerCommittedWindow commits windows through the real owner fence
// on the Firestore emulator and the real GCS writer, and reads
// omi_pushd_firestore_reads_total{op=~"custody_.*"} per committed window.
//
// Measured: 12, the pass line. Each fence check reads the deletion marker, the legal-hold
// gate and the conversation tombstone (3), before and after each of the two objects, and all
// four checks stay. Rev 2 estimated 10 with a 10.5 pass line; the per-object fence the
// custody lead requires adds the two checks the estimate missed (SCA-8622, 2026-12-11).
func TestCustodyFirestoreReadsPerCommittedWindow(t *testing.T) {
	docstoretest.Open(t) // skips without the emulator, or fails where it is required
	// With FIRESTORE_EMULATOR_HOST set the client dials its own connection and drops the
	// accounting interceptors, so the store is pointed at the emulator explicitly.
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		t.Fatal(err)
	}
	m := newMetrics()
	docs, err := docstore.Open(t.Context(), docstore.Config{
		Project: "demo-" + hex.EncodeToString(suffix), Emulator: host,
	}, custodyAccounting(m))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	objects, inserts := acceptingStorage(t)
	writer := newCustodian(objects, adapterConfig{
		privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef",
	}, pushdowner.Store{Docs: docs, Clock: clock.System{}})
	f := newCustodyFixture()
	ports := f.ports()
	ports.writer = writer
	c := newCustodySession("u", false, ports, ports.windows(16000, "root", false), m, f.session(m).log)
	const windows = 4
	for i := range windows {
		if audioErr := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "c", Start: float64(60 * i), PCM: seconds(60)}); audioErr != nil {
			t.Fatal(audioErr)
		}
	}
	committed := value(m.custodyWindows.WithLabelValues("committed"))
	reads := 0.0
	families, err := m.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != "omi_pushd_firestore_reads_total" {
			continue
		}
		for _, metric := range family.GetMetric() {
			for _, label := range metric.GetLabel() {
				if label.GetName() == "op" && len(label.GetValue()) > 8 && label.GetValue()[:8] == "custody_" {
					reads += metric.GetCounter().GetValue()
				}
			}
		}
	}
	perWindow := reads / committed
	t.Logf("C3 harness: %.1f Firestore reads per committed window (%v reads, %v windows, %d GCS creates)",
		perWindow, reads, committed, inserts.Load())
	if committed != windows || inserts.Load() != 2*windows {
		t.Fatalf("committed %v windows with %d creates, want %d and %d", committed, inserts.Load(), windows, 2*windows)
	}
	if perWindow > custodyReadsPassLine {
		t.Fatalf("%.1f Firestore reads per window exceeds the pass line of %d", perWindow, custodyReadsPassLine)
	}
}

// acceptingStorage is the GCS JSON API's multipart insert, accepting every create with a new
// generation and echoing its metadata, as GCS does for ifGenerationMatch=0 on a new name.
func acceptingStorage(t *testing.T) (*gcs.ObjectsService, *atomic.Int64) {
	t.Helper()
	var inserts atomic.Int64
	var mu sync.Mutex
	generation := int64(1733800000000000)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if r.Method != http.MethodPost || err != nil {
			w.WriteHeader(http.StatusNotImplemented)
			return
		}
		parts := multipart.NewReader(r.Body, params["boundary"])
		var object gcs.Object
		head, err := parts.NextPart()
		if err != nil || json.NewDecoder(head).Decode(&object) != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if media, mediaErr := parts.NextPart(); mediaErr == nil {
			if _, copyErr := io.Copy(io.Discard, media); copyErr != nil {
				t.Error(copyErr)
			}
		}
		inserts.Add(1)
		mu.Lock()
		generation++
		object.Generation = generation
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		if encodeErr := json.NewEncoder(w).Encode(object); encodeErr != nil {
			t.Error(encodeErr)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return client.Objects, &inserts
}
