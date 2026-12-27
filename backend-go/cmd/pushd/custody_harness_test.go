package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"mime"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The C3 harness for custody rev 2's pre-canary measurements, run on the integrated
// adapters: the C1 window buffer (internal/pushd WindowBuffer), the C2 token store
// (pushdrecord), the owner fence (pushdowner) and the GCS writer (pushdcustody). Both run in
// one process; the canary is sized again on the planned pod under the shadow load test.

// TestPrivateCloudCustodyMemoryHarness holds N private-cloud sockets, each with a 59 s window
// of 16 kHz PCM open in the real C1 buffer, while 64 closed sockets' drains are retained, and
// reports the heap per socket and the sockets one 512 Mi pod holds at 70 % (rev 2's pass
// line). N is PUSHD_CUSTODY_HARNESS_SOCKETS, 24 by default.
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
	s := privateCloudSinks(f)
	s.custody.windows = newC1Windows
	h := startHarness(t, testConfig(), s)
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
	eventually(t, "every run buffered", func() bool {
		return value(h.m.frames.WithLabelValues("101")) == float64(maxRetainedDrains+59*sockets)
	})
	runtime.GC()
	var after runtime.MemStats
	runtime.ReadMemStats(&after)
	perSocket := (int64(after.HeapInuse) - int64(before.HeapInuse)) / int64(sockets)
	budget := int64(512<<20) * 7 / 10
	t.Logf("C3 harness (C1 WindowBuffer): heap %d KiB per private-cloud socket with a 59 s window open "+
		"(PCM %d KiB), 64 drains retained; a 512 Mi pod at 70%% holds about %d such sockets",
		perSocket/1024, len(window)/1024, budget/max(perSocket, 1))
	if limit := int64(len(window)) + 512<<10; perSocket > limit {
		t.Fatalf("heap per socket %d KiB exceeds the window plus 512 KiB (%d KiB)", perSocket/1024, limit/1024)
	}
}

// TestIntegratedCustodyReadsPerWindowAndRelease drives a custody session on the real C1, C2,
// fence and writer against the Firestore emulator.
//
//   - Fence reads per committed window: 12, the owner's ceiling (four fence checks of three
//     reads each: deletion marker, legal-hold gate, tombstone, before and after the media and
//     the manifest). C2's token reads are metered apart (custody_token_*), per conversation.
//   - Row 1 and release: the token registers before buffering; after the tail the exact token
//     is cleared, the inventory marker removed and the record sealed.
//   - Rows 5 and 9: an unknown commit outcome holds the token; once the socket has settled,
//     shutdown stamps abandoned_at on exactly that token.
func TestIntegratedCustodyReadsPerWindowAndRelease(t *testing.T) {
	docstoretest.Open(t) // skips without the emulator, or fails where it is required
	// With FIRESTORE_EMULATOR_HOST set the client dials its own connection and drops the
	// accounting interceptors, so the stores are pointed at the emulator explicitly.
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		t.Fatal(err)
	}
	project := "demo-" + hex.EncodeToString(suffix)
	m := newMetrics()
	fenceDocs := openHarnessStore(t, project, host, custodyAccounting(m))
	tokenDocs := openHarnessStore(t, project, host, custodyTokenAccounting(m))
	raw := openHarnessStore(t, project, host, docstore.Accounting{Enabled: func(context.Context) bool { return false }})
	for _, cid := range []string{"c", "lost"} {
		ref := conversationRef(t, cid)
		if err := raw.Fenced(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
			return tx.Set(ref, map[string]any{"record_lane_owner": "batch_live_v1"})
		}); err != nil {
			t.Fatal(err)
		}
	}
	objects, inserts := storageStub(t, false, nil)
	writer := newCustodian(objects, adapterConfig{
		privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef",
	}, pushdowner.Store{Docs: fenceDocs, Clock: clock.System{}}, m)
	tokens := recordStore{pushdrecord.Store{
		Docs: tokenDocs, Clock: clock.System{},
		Producer: pushdrecord.Producer{Pod: "pushd-harness", StartedAt: float64(time.Now().Add(-time.Minute).Unix())},
		Config:   pushdrecord.Config{Stage: "prod", RefusedStamp: true, NativeWake: true},
	}}
	debtDocs := openHarnessStore(t, project, host, prefixedAccounting(m, "custody_debt_"))
	ports := custodyPorts{
		writer: writer, windows: newC1Windows, tokens: tokens,
		debt: pushdprojection.Debt{Docs: debtDocs, Clock: clock.System{}},
	}
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	ctx := t.Context()

	c := newCustodySession("u", false, ports, newC1Windows(16000, newCustodyRoot(), false, false), m, log)
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: "c"}); err != nil {
		t.Fatal(err)
	}
	const windows = 4
	for i := range windows {
		if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "c", Start: float64(60 * i), PCM: seconds(60)}); err != nil {
			t.Fatal(err)
		}
	}
	fenceReads, tokenReads, debtReads := custodyReads(t, m)
	committed := value(m.custodyWindows.WithLabelValues("committed"))
	t.Logf("C3 harness (integrated): %.1f fence reads and %.1f debt reads per committed window (%v and %v reads, %v windows, %d GCS creates); "+
		"%v token reads for one begin", fenceReads/committed, debtReads/committed, fenceReads, debtReads, committed, int64(len(inserts())), tokenReads)
	if committed != windows || int64(len(inserts())) != 2*windows || fenceReads != 12*windows || debtReads != windows {
		t.Fatalf("committed %v windows, %d creates, %v fence and %v debt reads; want %d, %d, %d, %d",
			committed, int64(len(inserts())), fenceReads, debtReads, windows, 2*windows, 12*windows, windows)
	}
	token := c.minted["c"]
	held := rowOf(t, raw, "c")
	if sessions := mapField(held, "record_upload_sessions"); sessions[token] == nil || held["record_pushd_tokens_held"] != true {
		t.Fatalf("the exact token and inventory marker must be held while the socket lives: %v", held)
	}
	c.tail(ctx)
	c.drain(ctx)
	released := rowOf(t, raw, "c")
	if sessions := mapField(released, "record_upload_sessions"); len(sessions) != 0 || released["record_pushd_tokens_held"] != nil ||
		value(m.custodySeals.WithLabelValues("sealed")) != 1 {
		t.Fatalf("after the drain the token is cleared, the marker removed and the record sealed: %v", released)
	}
	_, tokenReads, _ = custodyReads(t, m)
	t.Logf("C3 harness (integrated): %v token reads for one conversation's begin, clear and seal", tokenReads)

	lostPorts := ports
	lostPorts.writer = &failFirst{inner: writer}
	lost := newCustodySession("u", false, lostPorts, newC1Windows(16000, newCustodyRoot(), false, false), m, log)
	if err := lost.switchConversation(ctx, pushd.ConversationSwitch{To: "lost"}); err != nil {
		t.Fatal(err)
	}
	if err := lost.audio(ctx, pushd.CustodyRun{ConversationID: "lost", PCM: seconds(60)}); !errors.Is(err, errCustodyUnresolved) {
		t.Fatalf("unknown outcome = %v", err)
	}
	lostToken := lost.minted["lost"]
	lost.tail(ctx)
	r := newDrainRegistry(m, log)
	r.handoff(ctx, lost)
	if err := r.shutdown(ctx, time.Second); err != nil {
		t.Fatal(err)
	}
	sessions := mapField(rowOf(t, raw, "lost"), "record_upload_sessions")
	producer := mapField(sessions, lostToken)
	if len(sessions) != 1 || producer["abandoned_at"] == nil {
		t.Fatalf("the settled socket's exact token must carry abandoned_at: %v", sessions)
	}
}

// failFirst fails its first commit with an unknown storage outcome.
type failFirst struct {
	inner  custodian
	failed atomic.Bool
}

func (f *failFirst) Commit(ctx context.Context, uid string, encrypted bool, w pushd.SealedWindow) (pushd.Receipt, error) {
	if f.failed.CompareAndSwap(false, true) {
		return pushd.Receipt{}, pushdcustody.ErrStorage
	}
	return f.inner.Commit(ctx, uid, encrypted, w)
}

// custodyReads sums omi_pushd_firestore_reads_total for the fence (custody_*), the token
// store (custody_token_*) and the debt marker (custody_debt_*).
func custodyReads(t *testing.T, m *metrics) (fence, token, debt float64) {
	t.Helper()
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
				switch op := label.GetValue(); {
				case label.GetName() != "op":
				case strings.HasPrefix(op, "custody_token_"):
					token += metric.GetCounter().GetValue()
				case strings.HasPrefix(op, "custody_debt_"):
					debt += metric.GetCounter().GetValue()
				case strings.HasPrefix(op, "custody_"):
					fence += metric.GetCounter().GetValue()
				}
			}
		}
	}
	return fence, token, debt
}

func openHarnessStore(t *testing.T, project, host string, accounting docstore.Accounting) *docstore.Store {
	t.Helper()
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, accounting)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	return docs
}

// harnessOwner is the docstore.Live of the harness's owner.
type harnessOwner string

func (o harnessOwner) Tenant() string { return string(o) }
func (harnessOwner) Err() error       { return nil }

func conversationRef(t *testing.T, cid string) docstore.Ref {
	t.Helper()
	ref, err := docstore.Doc("users", "u", "conversations", cid)
	if err != nil {
		t.Fatal(err)
	}
	return ref
}

// mapField is fields[key] as a map, or nil when absent or another type.
func mapField(fields map[string]any, key string) map[string]any {
	if value, ok := fields[key].(map[string]any); ok {
		return value
	}
	return nil
}

func rowOf(t *testing.T, raw *docstore.Store, cid string) map[string]any {
	t.Helper()
	ref := conversationRef(t, cid)
	var fields map[string]any
	if err := raw.FencedRead(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
		_, err := tx.Get(ref, &fields)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	return fields
}

func storageStub(t *testing.T, reject bool, capture func(gcs.Object, []byte)) (*gcs.ObjectsService, func() []string) {
	t.Helper()
	inserts := []string{}
	var mu sync.Mutex
	generation := int64(1733800000000000)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet && strings.Contains(r.URL.Path, "/b/private/o/") {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if r.Method != http.MethodPost || err != nil {
			w.WriteHeader(http.StatusNotImplemented)
			return
		}
		parts := multipart.NewReader(r.Body, params["boundary"])
		var object gcs.Object
		head, err := parts.NextPart()
		if reject || err != nil || json.NewDecoder(head).Decode(&object) != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		media, err := parts.NextPart()
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		raw, err := io.ReadAll(media)
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		_, path, _ := strings.Cut(r.URL.Path, "/b/")
		object.Bucket, _, _ = strings.Cut(path, "/")
		object.Size = uint64(len(raw))
		mu.Lock()
		generation++
		object.Generation = generation
		if capture != nil {
			capture(object, raw)
		}
		inserts = append(inserts, uploadHash(t, &object, raw))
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
	return client.Objects, func() []string {
		mu.Lock()
		defer mu.Unlock()
		return append([]string{}, inserts...)
	}
}

func uploadHash(t *testing.T, obj *gcs.Object, payload []byte) string {
	t.Helper()
	plaintext := payload
	if obj.Metadata["encrypted"] == "true" {
		opened, used, err := crypt.New("0123456789abcdef0123456789abcdef").OpenAudioChunk("u", payload)
		if err != nil || used != len(payload) {
			t.Errorf("custody encryption: %v", err)
		}
		plaintext = opened
	}
	hash := sha256.Sum256(plaintext)
	if hex.EncodeToString(hash[:]) != obj.Metadata["sha256"] {
		t.Error("digest does not match stored object")
	}
	encoded, err := json.Marshal([]any{obj.Bucket, obj.Name, obj.Metadata, len(payload), strconv.FormatInt(obj.Generation, 10)})
	if err != nil {
		t.Error(err)
	}
	digest := sha256.Sum256(encoded)
	return hex.EncodeToString(digest[:])
}
