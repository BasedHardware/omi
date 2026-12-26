package conversationviews

import (
	"context"
	"encoding/json"
	"go/build"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// SCA-9236: the capture poll (GET /v1/conversations, Go serves only statuses=in_progress&limit=1)
// checks the deletion marker at admission only, as Python's route does
// (backend/routers/conversations.py:1443-1455, Depends(auth.get_current_user_uid) ->
// backend/utils/other/endpoints.py:121-134). These tests run the route on a real apix server
// whose gate reads the marker from the emulator, through a store that counts Firestore RPCs.

const capturePollPath = "/v1/conversations?statuses=in_progress&limit=1"

// meteredFixture is the capture poll mounted behind an emulator-backed gate, with every
// Firestore read counted by collection and any write failing the test.
type meteredFixture struct {
	t     *testing.T
	bench docstoretest.Bench
	store *Store
	http  http.Handler
	mu    sync.Mutex
	reads map[string]int
	after func() // runs once the gate has read the marker, before the handler
}

// markerGate is the shell's deletion gate as apid wires it (cmd/apid batch.Status), uncached.
type markerGate struct{ f *meteredFixture }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.f.store.docs.ReadDeletionMarker(ctx, tenant)
	if g.f.after != nil {
		g.f.after()
	}
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func newMeteredFixture(t *testing.T, now time.Time) *meteredFixture {
	t.Helper()
	f := &meteredFixture{t: t, bench: docstoretest.Open(t), reads: map[string]int{}}
	host := os.Getenv(docstoretest.HostEnv)
	// The SDK's automatic emulator connection bypasses accounting interceptors.
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(f.bench.Raw.Doc("users/"+ownerID).Path, "/")[1]
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, count int) {
			f.mu.Lock()
			f.reads[collection] += count
			f.mu.Unlock()
		},
		// The emulator returns no execution stats, so a count() is metered at its lower
		// bound, one read per 1,000 matches: what Firestore bills for an index-only count.
		ReadEstimate: func(_ string, count int) {
			f.mu.Lock()
			f.reads["count"] += count
			f.mu.Unlock()
		},
		Write: func(collection, operation, _ string) {
			t.Errorf("guard: the capture poll wrote %s (%s)", collection, operation)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	f.store = New(docs, crypt.New("")).WithList(ListConfig{
		MaxDocuments: 25_000, ReadBudget: 24 * time.Second, Zones: rowfacts.NewZoneCache(4),
	}, clock.Fixed{T: now}, nil)
	kit, err := apitest.Mount(conversations.Unit(f.store, clock.Fixed{T: now}), apitest.Deps{Gate: markerGate{f}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	f.http = kit.Handler()
	return f
}

func (f *meteredFixture) get(path string) *httptest.ResponseRecorder {
	f.t.Helper()
	req := httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	rec := httptest.NewRecorder()
	f.http.ServeHTTP(rec, req)
	return rec
}

// take returns and resets the reads counted so far: marker reads, then everything else.
func (f *meteredFixture) take() (marker, data int) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for collection, n := range f.reads {
		if collection == docstore.MarkerCollection {
			marker += n
		} else {
			data += n
		}
	}
	clear(f.reads)
	return marker, data
}

func (f *meteredFixture) markDeleting(status string) {
	f.t.Helper()
	if _, err := f.bench.Raw.Doc(docstore.MarkerCollection+"/"+ownerID).Set(context.Background(), map[string]any{"wipe_status": status}); err != nil {
		f.t.Error(err)
	}
}

func seedCapture(t *testing.T, b docstoretest.Bench, created time.Time) {
	t.Helper()
	// A capture row as the listen path stores it: the list's wire needs its clock fields.
	seedDetail(t, b, "live", map[string]any{"status": "in_progress", "discarded": false, "created_at": created,
		"started_at": created, "finished_at": created.Add(7 * time.Second)})
}

// Guard (1): the store behind the capture poll has no Redis, queue or SQL client to write
// with (static), and serving it writes nothing to Firestore (instrumented: any write RPC
// fails the test above). Mount refuses a listed route that is not a pure read behind the
// gate (apix TestAdmissionOnlyRouteMountsOnlyAsAPureReadBehindTheGate).
func TestCapturePollAdmissionOnlyGuard(t *testing.T) {
	pkg, err := build.Default.ImportDir(".", 0)
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range pkg.Imports {
		for _, forbidden := range []string{"/platform/redisx", "/internal/queue", "/platform/pg", "jackc/pgx", "/platform/batchq"} {
			if strings.Contains(path, forbidden) {
				t.Errorf("guard: the capture poll's store imports %s, a writer outside Firestore", path)
			}
		}
	}
	now := time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)
	f := newMeteredFixture(t, now)
	seedCapture(t, f.bench, now.Add(-time.Minute))
	if got := f.get(capturePollPath); got.Code != http.StatusOK {
		t.Fatalf("capture poll %d %s", got.Code, got.Body)
	}
}

// (2) A marker present at admission: Python's exact refusal, and no data read.
func TestCapturePollMarkerAtAdmission(t *testing.T) {
	now := time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)
	f := newMeteredFixture(t, now)
	seedCapture(t, f.bench, now.Add(-time.Minute))
	for status, code := range map[string]string{"pending_deletion": "account_pending_deletion", "running": "account_deletion_in_progress"} {
		f.markDeleting(status)
		got := f.get(capturePollPath)
		// endpoints.py:126-134: 403 {"detail": {"code", "status", "retryable": false}}.
		// Every field is required and no other is allowed.
		var body struct {
			Detail *struct {
				Code      *string `json:"code"`
				Status    *string `json:"status"`
				Retryable *bool   `json:"retryable"`
			} `json:"detail"`
		}
		decoder := json.NewDecoder(got.Body)
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(&body); err != nil || got.Code != http.StatusForbidden || body.Detail == nil ||
			body.Detail.Code == nil || *body.Detail.Code != code || body.Detail.Status == nil || *body.Detail.Status != status ||
			body.Detail.Retryable == nil || *body.Detail.Retryable {
			t.Fatalf("%s: %d %+v (%v), want 403 {detail: {code: %s, status: %s, retryable: false}}", status, got.Code, body.Detail, err, code, status)
		}
		if marker, data := f.take(); marker != 1 || data != 0 {
			t.Fatalf("%s: %d marker and %d data reads; want only the gate's marker read", status, marker, data)
		}
	}
}

// (3) A marker created between admission and the data read. Python: the auth dependency
// already returned (endpoints.py:121-134), and get_conversations (routers/conversations.py:1455,
// database/conversations.py:2809) reads no marker and runs no transaction, so it answers 200
// with the rows. Go's capture poll now answers the same. A route not on the admission-only
// list (the count) keeps its in-transaction fence and refuses.
func TestCapturePollMarkerAfterAdmission(t *testing.T) {
	now := time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)
	f := newMeteredFixture(t, now)
	seedCapture(t, f.bench, now.Add(-time.Minute))
	f.after = func() { f.markDeleting("running") }
	got := f.get(capturePollPath)
	var rows []map[string]any
	if err := json.Unmarshal(got.Body.Bytes(), &rows); err != nil || got.Code != http.StatusOK || len(rows) != 1 || rows[0]["id"] != "live" {
		t.Fatalf("capture poll after a marker raced admission: %d %s; Python answers 200 with the row", got.Code, got.Body)
	}
	if _, err := f.bench.Raw.Doc(docstore.MarkerCollection + "/" + ownerID).Delete(context.Background()); err != nil {
		t.Fatal(err)
	}
	if got := f.get("/v1/conversations/count?statuses=in_progress"); got.Code != http.StatusForbidden {
		t.Fatalf("a fenced route ignored a marker written after admission: %d %s", got.Code, got.Body)
	}
}

// (4) Firestore reads per capture poll, measured: the marker reads (gate, in-transaction
// fence) and the data reads, on the admission-only path and on the fenced path it replaces.
func TestCapturePollReadCounts(t *testing.T) {
	now := time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)
	for _, seeded := range []bool{false, true} {
		t.Run(map[bool]string{false: "empty", true: "one row"}[seeded], func(t *testing.T) { readCounts(t, now, seeded) })
	}
}

func readCounts(t *testing.T, now time.Time, seeded bool) {
	t.Helper()
	f := newMeteredFixture(t, now)
	if seeded {
		seedCapture(t, f.bench, now.Add(-time.Minute))
	}
	if got := f.get(capturePollPath); got.Code != http.StatusOK {
		t.Fatalf("capture poll %d %s", got.Code, got.Body)
	}
	gateMarker, data := f.take()
	// The same read through a call the gate did not admit: the fence this change removes.
	poll := conversations.Filter{Now: now, Limit: 1, Statuses: []string{"in_progress"}}
	if _, err := f.store.ListPage(t.Context(), apitest.CallForTest(t, ownerID), poll); err != nil {
		t.Fatal(err)
	}
	fenceMarker, fencedData := f.take()
	t.Logf("READCOUNT capture_poll rows=%v after: gate_marker=%d tx_marker=0 data=%d | before: gate_marker=%d tx_marker=%d data=%d",
		seeded, gateMarker, data, gateMarker, fenceMarker, fencedData)
	if gateMarker != 1 || fenceMarker != 1 || data != fencedData {
		t.Fatalf("rows=%v: gate %d, fence %d, data %d vs %d", seeded, gateMarker, fenceMarker, data, fencedData)
	}
}
