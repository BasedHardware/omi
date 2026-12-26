package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// pythonAnswer is one response of Python's GET /v2/sync-local-files/{job_id}, recorded by
// testdata/statuspoll/record.py from the real route.
type pythonAnswer struct {
	Status     int    `json:"status"`
	Body       string `json:"body"`
	RetryAfter string `json:"retry_after"`
}

type pythonGoldens struct {
	Key     string `json:"key"`
	Session []struct {
		Workerd string       `json:"workerd"`
		Python  pythonAnswer `json:"python"`
	} `json:"session"`
	ClassA map[string]pythonAnswer `json:"class_a"`
	ClassB map[string]pythonAnswer `json:"class_b"`
}

const (
	goldenUID    = "parity-owner"
	goldenHandle = "bp_go_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)

func loadGoldens(t *testing.T) pythonGoldens {
	t.Helper()
	raw, err := os.ReadFile("testdata/statuspoll/python.json")
	var g pythonGoldens
	if err == nil {
		err = json.Unmarshal(raw, &g)
	}
	if err != nil || len(g.Session) == 0 {
		t.Fatalf("goldens: %v", err)
	}
	return g
}

type goldenCache struct {
	keys   *[]string
	refuse bool
}

func (c goldenCache) cache() synchttp.RedisCache {
	return synchttp.RedisCache{Stage: "local", Eval: func(_ context.Context, _ apix.Call, _, key string, _ ...string) (int64, error) {
		*c.keys = append(*c.keys, key)
		if c.refuse {
			return 0, nil
		}
		return 1, nil
	}}
}

func pollGolden(t *testing.T, session func(context.Context, apix.Call, string) (synchttp.Status, error), refuse bool, query string) (*httptest.ResponseRecorder, []string) {
	t.Helper()
	var keys []string
	u, err := synchttp.StatusPollUnit(synchttp.Ports{Cache: goldenCache{keys: &keys, refuse: refuse}.cache(), Processor: syncreceipts.Lookup{Session: session}})
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/sync-local-files/"+goldenHandle+query, nil)
	req.Header.Set("Authorization", apitest.Bearer(goldenUID))
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, req)
	return w, keys
}

func sameAnswer(t *testing.T, name string, w *httptest.ResponseRecorder, want pythonAnswer) {
	t.Helper()
	if w.Code != want.Status || w.Body.String() != want.Body || w.Header().Get("Retry-After") != want.RetryAfter {
		t.Errorf("%s:\n go     %d %s (Retry-After %q)\n python %d %s (Retry-After %q)", name, w.Code, w.Body, w.Header().Get("Retry-After"), want.Status, want.Body, want.RetryAfter)
	}
}

// Class A parity: for each workerd session-status reply, apid answers byte for byte what
// Python's route answers for the same reply, and charges the same Redis key.
func TestStatusPollMatchesPython(t *testing.T) {
	g := loadGoldens(t)
	for i, s := range g.Session {
		// The fixture is genuine workerd wire: sessionstore.UploadStatus marshals it unchanged.
		var u sessionstore.UploadStatus
		if err := json.Unmarshal([]byte(s.Workerd), &u); err != nil {
			t.Fatal(err)
		}
		if again, err := json.Marshal(u); err != nil || string(again) != s.Workerd {
			t.Fatalf("fixture %d is not workerd wire:\n%s\n%s", i, again, s.Workerd)
		}
		w, keys := pollGolden(t, func(context.Context, apix.Call, string) (synchttp.Status, error) { return uploadStatus(u), nil }, false, "")
		sameAnswer(t, fmt.Sprintf("session %d (%s %s)", i, u.Status, u.Reason), w, s.Python)
		if len(keys) != 1 || keys[0] != g.Key {
			t.Errorf("poll counter key %v, Python's %s", keys, g.Key)
		}
	}
	absent := func(context.Context, apix.Call, string) (synchttp.Status, error) {
		return synchttp.Status{}, syncreceipts.ErrNoSession
	}
	down := func(context.Context, apix.Call, string) (synchttp.Status, error) {
		return synchttp.Status{}, fmt.Errorf("postgres down")
	}
	w, _ := pollGolden(t, absent, false, "")
	sameAnswer(t, "absent", w, g.ClassA["absent"])
	w, _ = pollGolden(t, down, false, "")
	sameAnswer(t, "unavailable", w, g.ClassA["unavailable"])
	w, _ = pollGolden(t, absent, true, "")
	sameAnswer(t, "throttled", w, g.ClassA["throttled"])
	w, _ = pollGolden(t, absent, false, "?surface_open=maybe")
	sameAnswer(t, "surface_open_invalid", w, g.ClassA["surface_open_invalid"])
	// Class B and C stay on Python (the URL map's regex). Python's recorded answers pin
	// them for the cleanup; apid answers a misrouted one with the retrying 503 (synchttp
	// TestStatusPollGuardReadsNothing).
	if len(g.ClassB) != 12 || g.ClassB["b1_short_no_row"].Status != 404 || g.ClassB["b2_over_128"].Status != 404 {
		t.Errorf("class B goldens %v", g.ClassB)
	}
}

// One apid serving synchttp-status-poll alone on the emulator, Redis and Postgres. Only a cache miss
// costs a Firestore read, the shell's deletion-marker get. The unit reads none,
// including on a session miss, an erased tenant or a misrouted id. firestoreTap counts every
// RPC apid sends the emulator.
func TestStatusPollHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("x", 32))
	t.Setenv("APID_DATABASE_URL", audioDatabase(t))
	uid := redistest.Unique(t, "poller-")
	keys, token := firebaseFixture(t, os.Getenv("FIRESTORE_PROJECT"), uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)

	tap, proxy := newFirestoreTap(t, os.Getenv("FIRESTORE_EMULATOR_HOST"))
	t.Setenv("FIRESTORE_EMULATOR_HOST", proxy)
	api, ops := startSelected(t, &batch{}, "read-only", "--allowlist="+synchttp.StatusPollName)
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	awaitReady(t, client, "http://"+ops.String()+"/readyz")
	base := "http://" + api.String() + "/v2/sync-local-files/"

	deps := &batch{}
	if err := deps.openQueue(t.Context(), true); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := deps.close(); err != nil {
			t.Error(err)
		}
	}()
	store := sessionstore.New(deps.audioPool, deps.jobs)
	capture := float64(time.Now().Unix())
	key := session.Key(uid, capture, sha256.Sum256([]byte("status-poll")))
	if err := deps.jobs.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		_, _, err := store.Admit(t.Context(), sc.Admitting(), session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
		return err
	}); err != nil {
		t.Fatal(err)
	}
	handle := key.UploadID()
	workerd := func() []byte {
		var u sessionstore.UploadStatus
		if err := deps.jobs.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			var err error
			u, err = store.Status(t.Context(), sc.Admitting(), handle)
			return err
		}); err != nil {
			t.Fatal(err)
		}
		raw, err := json.Marshal(uploadStatus(u))
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	poll := func(name, id string, status int, want string, marker bool) {
		t.Helper()
		tap.start()
		got := apidRequest(t, client, http.MethodGet, base+id, token, status)
		reads := tap.stop()
		if want != "" && string(got) != want {
			t.Errorf("%s: %s, want %s", name, got, want)
		}
		t.Logf("%s: %d, Firestore RPCs %v", name, status, reads)
		// The gate reads the marker through the marker cache: one read on a miss, none on a hit,
		// and nothing else.
		wantReads := map[string]int{}
		if marker {
			wantReads[docstore.MarkerCollection] = 1
		}
		if !maps.Equal(reads, wantReads) {
			t.Errorf("%s: Firestore reads %v, want %v", name, reads, wantReads)
		}
	}
	retrying := `{"detail":"Sync recovery finalization is retrying; local audio remains available."}`
	notFound := `{"detail":"Sync job not found"}`

	poll("pending session", handle, 200, string(workerd()), true) // cold: the cache has no entry
	if _, err := deps.audioPool.Exec(t.Context(), "UPDATE session_chunks SET state='failed' WHERE uid=$1 AND chunk_key=$2", uid, string(key)); err != nil {
		t.Fatal(err)
	}
	poll("settled session", handle, 200, string(workerd()), false) // a hit within the 30 s TTL
	poll("absent session", "bp_go_"+strings.Repeat("e", 64), 404, notFound, false)
	poll("misrouted wal handoff", "bp_wh_x", 503, retrying, false)
	poll("misrouted malformed", "bp_go_"+strings.Repeat("E", 64), 503, retrying, false)

	// Python's admit_sync_job_poll and apid charge one counter: rl:[stage:]sync_job_poll:{uid}.
	counter := strings.Replace(loadGoldens(t).Key, goldenUID, uid, 1)
	rc := redistest.Open(t, os.Getenv)
	for _, tc := range []struct {
		count   string
		expires bool
	}{{"39", false}, {"40", false}, {"40", true}} {
		args := []string{"SET", counter, tc.count}
		if tc.expires {
			args = append(args, "EX", "7")
		}
		if _, err := rc.Do(t.Context(), args...); err != nil {
			t.Fatal(err)
		}
		if tc.count == "39" {
			poll("last slot", handle, 200, string(workerd()), false)
		} else {
			poll("shared counter spent", handle, 429, `{"detail":"Sync job polling too frequent; retry later"}`, false)
		}
		if got, ok, err := rc.Get(t.Context(), counter); err != nil || !ok || got != "40" {
			t.Errorf("poll count = %q, want 40: %v", got, err)
		}
		want := 20 * time.Second
		if tc.expires {
			want = 7 * time.Second
		}
		if ttl, _, expires, err := rc.TTL(t.Context(), counter); err != nil || !expires || ttl < want-time.Second || ttl > want {
			t.Errorf("starting at %s, expiring %t: got TTL %v, want %v: %v", tc.count, tc.expires, ttl, want, err)
		}
	}
	if _, err := rc.Do(t.Context(), "DEL", counter); err != nil {
		t.Fatal(err)
	}

	if err := deps.jobs.Erase(t.Context(), uid, func() error { return nil }); err != nil {
		t.Fatal(err)
	}
	poll("erased tenant", handle, 404, notFound, false)

	deletionmarkercachetest.Mark(t, rc, bench, uid, map[string]any{"wipe_status": "pending"})
	poll("deletion pending", handle, 403, "", true) // the writer fence voided the entry
	metrics := apidRequest(t, client, http.MethodGet, "http://"+ops.String()+"/metrics", "", 200)
	// Misroutes and the deletion refusal never reach the counter.
	for _, line := range []string{"omi_apid_sync_job_poll_requests_total 7\n", "omi_apid_sync_job_poll_throttled_total 2\n", "omi_apid_sync_job_poll_limiter_fallback_total 0\n"} {
		if !bytes.Contains(metrics, []byte(line)) {
			t.Errorf("metrics lack %q", line)
		}
	}
}
