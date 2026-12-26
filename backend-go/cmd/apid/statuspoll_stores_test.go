package main

import (
	"bytes"
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncintake"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type storedPoll struct {
	Deadline    string                    `json:"deadline"`
	People      bool                      `json:"people"`
	Protection  string                    `json:"protection"`
	Cache       bool                      `json:"cache"`
	Object      *archiveFixture           `json:"object"`
	Sealed      []byte                    `json:"sealed"`
	WAV         []byte                    `json:"wav"`
	Experiments string                    `json:"experiments"`
	Levers      string                    `json:"levers"`
	Input       json.RawMessage           `json:"input"`
	Changed     map[string]any            `json:"changed"`
	Name        string                    `json:"name"`
	Path        string                    `json:"path"`
	Docs        map[string]map[string]any `json:"docs"`
	Seed        string                    `json:"seed"`
	Status      int                       `json:"status"`
	Headers     map[string]string         `json:"headers"`
	Body        any                       `json:"body"`
	Counter     int                       `json:"counter"`
}

func pollNumbers(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case map[string]any:
		if stamp, ok := x["$timestamp"].(string); ok {
			instant, err := time.Parse(time.RFC3339Nano, stamp)
			if err != nil {
				t.Fatal(err)
			}
			return instant.UTC()
		}
		for k, value := range x {
			x[k] = pollNumbers(t, value)
		}
	case []any:
		for i, value := range x {
			x[i] = pollNumbers(t, value)
		}
	case json.Number:
		if n, err := x.Int64(); err == nil {
			return n
		}
		f, err := x.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	}
	return v
}

func TestStatusPollStores(t *testing.T) {
	replayPollCases(t, "testdata/statuspoll/stores.json")
}

func TestSyncPrivacy(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "dev")
	replayPollCases(t, "testdata/syncupload/privacy.json")
}

func replayPollCases(t *testing.T, path string) {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cases []storedPoll
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if err = d.Decode(&cases); err != nil || len(cases) == 0 {
		t.Fatalf("fixtures: %v", err)
	}
	for i, tc := range cases {
		// Each paired PUT adds the receipt ledger to the preceding GET seed.
		if strings.HasPrefix(tc.Name, "probe-original-") {
			if i == 0 || tc.Name != "probe-"+cases[i-1].Name {
				t.Fatalf("missing GET fixture for %s", tc.Name)
			}
			maps.Copy(tc.Docs, cases[i-1].Docs)
			tc.Object = cases[i-1].Object
		}
		t.Run(tc.Name, func(t *testing.T) { tc.replayAs(t, "uid-test-sync") })
	}
}

func (tc storedPoll) replayAs(t *testing.T, uid string) {
	t.Helper()
	commit := tc.Path == "held-audio/commit"
	if tc.Input != nil && !commit && tc.Path != "probe" {
		uid = uploadOwner
	}
	if len(tc.Changed) != 0 && !commit && tc.Path != "probe" {
		t.Fatal("unexpected Python document changes")
	}
	counter := "rl:dev:sync_job_poll:" + uid
	if strings.HasPrefix(tc.Path, "held-audio") {
		counter = "rl:sync:held_local_replay:" + uid
	}
	const job = "dev:sync_job:legacy"
	db := docstoretest.Open(t)
	rc := redistest.Open(t, os.Getenv)
	slot := "dev:sync_backfill:inflight:" + uid
	const lease = "dev:sync_job_lock:legacy"
	if _, err := rc.Do(t.Context(), "DEL", counter, job, slot, lease); err != nil {
		t.Fatal(err)
	}
	expectedLease := ""
	if strings.HasPrefix(tc.Name, "leased-") {
		expectedLease = "active-worker"
		if _, err := rc.Do(t.Context(), "SET", lease, expectedLease); err != nil {
			t.Fatal(err)
		}
	}
	expectedSlot := ""
	if tc.Name == "partial-backfill" {
		expectedSlot = "next-job"
		if _, err := rc.Do(t.Context(), "SET", slot, expectedSlot); err != nil {
			t.Fatal(err)
		}
	}
	if tc.Seed != "" {
		if _, err := rc.Do(t.Context(), "SET", job, tc.Seed); err != nil {
			t.Fatal(err)
		}
	}
	if commit {
		if _, err := rc.Del(t.Context(), "user:"+uid+":data_protection_level", "people_stats:v1:"+uid+":generation"); err != nil {
			t.Fatal(err)
		}
		if _, err := rc.Do(t.Context(), "SET", heldSummaryKey, "summary"); err != nil {
			t.Fatal(err)
		}
	}
	if tc.Name == "commit-throttled" || tc.Name == "held-throttled" || tc.Name == "wav-throttled" {
		if _, err := rc.Do(t.Context(), "SET", counter, "120", "EX", "60"); err != nil {
			t.Fatal(err)
		}
	}
	if tc.Name == "limit" {
		if _, err := rc.Do(t.Context(), "SET", counter, "40", "EX", "20"); err != nil {
			t.Fatal(err)
		}
	}
	for path, fields := range tc.Docs {
		if strings.HasSuffix(path, "backlog_release/gate") && tc.Name != "heartbeat-stale" {
			fields["updated_at"] = time.Now().Unix()
		}
		if _, err := db.Raw.Doc(path).Set(t.Context(), pollNumbers(t, fields)); err != nil {
			t.Fatal(err)
		}
	}
	markers, err := deletionmarkercache.New(db.Store, nil, "demo-poll", "", time.Second, clock.System{}, prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	b := &batch{redis: rc, markers: markers, docs: db.Store}
	kit, req := tc.request(t, b)
	if !strings.HasSuffix(tc.Name, "unauthenticated") {
		req.Header.Set("Authorization", apitest.Bearer(uid))
	}
	if strings.HasPrefix(tc.Name, "repair") {
		req.Header.Set("X-Omi-Custody-Repair-Protocol", "1")
	}
	w := httptest.NewRecorder()
	kit.ServeHTTP(w, req)
	tc.check(t, w)
	count, _, err := rc.Get(t.Context(), counter)
	if err != nil || count != "" && count != strconv.Itoa(tc.Counter) || count == "" && tc.Counter != 0 {
		t.Errorf("counter %q want %d: %v", count, tc.Counter, err)
	}
	if value, _, err := rc.Get(t.Context(), lease); err != nil || value != expectedLease {
		t.Errorf("lease %q: %v", value, err)
	}
	if value, _, err := rc.Get(t.Context(), slot); err != nil || value != expectedSlot {
		t.Errorf("backfill slot %q: %v", value, err)
	}
	if value, _, err := rc.Get(t.Context(), job); err != nil || value != tc.Seed {
		t.Errorf("changed legacy job: %v", err)
	}
	if commit {
		_, found, err := rc.Get(t.Context(), heldSummaryKey)
		if err != nil || found != tc.Cache {
			t.Errorf("summary present=%t want %t: %v", found, tc.Cache, err)
		}
		if value, _, err := rc.Get(t.Context(), "user:"+uid+":data_protection_level"); err != nil || value != tc.Protection {
			t.Errorf("protection %q want %q %v", value, tc.Protection, err)
		}
		if value, ok, err := rc.Get(t.Context(), "people_stats:v1:"+uid+":generation"); err != nil || ok != tc.People || ok && len(value) != 32 {
			t.Errorf("people generation present %v want %v %v", ok, tc.People, err)
		}
		tc.checkCommit(t, db)
		return
	}
	for path, v := range tc.Changed {
		tc.Docs[path] = pollValue[map[string]any](pollNumbers(t, v))
	}
	for path, want := range tc.Docs {
		got, err := db.Raw.Doc(path).Get(t.Context())
		if err != nil || !samePollJSON(t, typedCommitValue(got.Data()), typedCommitValue(want)) {
			t.Errorf("changed %s: %v", path, err)
		}
	}
}

func (tc storedPoll) check(t *testing.T, w *httptest.ResponseRecorder) {
	t.Helper()
	var got any
	d := json.NewDecoder(bytes.NewReader(w.Body.Bytes()))
	d.UseNumber()
	switch {
	case tc.Status == 204:
		if w.Code != 204 || w.Body.Len() != 0 {
			t.Errorf("expected empty response, got %d %s", w.Code, w.Body)
		}
	case tc.WAV != nil:
		if w.Code != tc.Status || !bytes.Equal(w.Body.Bytes(), tc.WAV) {
			t.Errorf("WAV mismatch: %d, %d bytes", w.Code, w.Body.Len())
		}
	case tc.Status == 500:
		if w.Code != tc.Status || !samePollJSON(t, map[string]string{"$text": w.Body.String()}, tc.Body) {
			t.Errorf("failure mismatch: %d %s", w.Code, w.Body)
		}
	case d.Decode(&got) != nil || w.Code != tc.Status || !samePollJSON(t, got, tc.Body):
		t.Errorf("Go %d %s, Python %d %v", w.Code, w.Body, tc.Status, tc.Body)
	}
	for _, key := range []string{"content-type", "retry-after", "cache-control", "x-omi-sync-disabled", "www-authenticate", "x-omi-wal-receipt"} {
		if w.Header().Get(key) != tc.Headers[key] {
			t.Errorf("%s: %q want %q", key, w.Header().Get(key), tc.Headers[key])
		}
	}
}

func samePollJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}

func (tc storedPoll) request(t *testing.T, b *batch) (http.Handler, *http.Request) {
	t.Helper()
	t.Setenv("FIRESTORE_READ_LEVERS", tc.Levers)
	deps := apitest.Deps{Gate: b, Limiter: b}
	if tc.Path == "held-audio/commit" {
		t.Setenv("ENCRYPTION_SECRET", strings.Repeat("a", 32))
		u := b.commitUnit(clock.Fixed{T: time.Unix(1800000100, 0).UTC()})
		deps.ActivityHook = apitest.IgnoreActivity
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files/"+tc.Path, bytes.NewReader(tc.Input))
		req.Header.Set("Content-Type", "application/json")
		return apitest.Open(t, u, deps).Handler(), req
	}
	if tc.Sealed != nil {
		u := tc.heldAudio(t, b)
		return apitest.Open(t, u, deps).Handler(), httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/sync-local-files/"+tc.Path, nil)
	}
	if strings.HasPrefix(tc.Path, "held-audio") {
		t.Setenv("OMI_ENV_STAGE", "dev")
		b.metrics = prometheus.NewRegistry()
		u, err := b.heldManifest()
		if err != nil {
			t.Fatal(err)
		}
		return apitest.Open(t, u, deps).Handler(), httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/sync-local-files/"+tc.Path, nil)
	}
	if tc.Path == "probe" {
		t.Setenv("OMI_RELIABILITY_EXPERIMENTS", tc.Experiments)
		r := uploadProbeReader{skipPercent: statusSkipPercent(), frames: b.pollFrames, Store: &syncintake.Store{Docs: b.docs, Stage: "dev", Clock: clock.Fixed{T: time.Unix(1800000100, 0)}}, verify: tc.Object.verifier(t)}
		u, err := synchttp.UploadUnit(synchttp.Ports{Store: b.uploadMetadata(), Clock: clock.System{}, Cache: b.pollCache("dev"), Secret: []byte("fixture")}, r, userstail.BYOKHeaders())
		if err != nil {
			t.Fatal(err)
		}
		deps.ActivityHook = apitest.IgnoreActivity
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPut, "/v2/sync-local-files", bytes.NewReader(tc.Input))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Omi-Wal-Receipt", "lookup")
		return apitest.Open(t, u, deps).Handler(), req
	}
	if tc.Input != nil {
		selected, err := registry{full((*batch).syncPrivacy)}.resolveRoutes(ModeRoutes, []string{"synchttp-privacy-check"}, map[RouteKey]bool{{"POST", "/v2/sync-local-files/privacy-check"}: true})
		if err != nil || len(selected) != 1 {
			t.Fatalf("selection: %v", err)
		}
		u, err := selected[0].bind(b)
		if err != nil {
			t.Fatal(err)
		}
		deps.ActivityHook = apitest.IgnoreActivity
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files/privacy-check", bytes.NewReader(tc.Input))
		req.Header.Set("Content-Type", "application/json")
		return apitest.Open(t, u, deps).Handler(), req
	}
	t.Setenv("OMI_RELIABILITY_EXPERIMENTS", tc.Experiments)
	t.Setenv("SYNC_STATUS_READ_DEADLINE_SECONDS", tc.Deadline)
	ports := synchttp.Ports{Cache: b.pollCache("dev"), Clock: clock.System{}, StatusReadBudget: statusReadBudget(), Processor: &pollReader{verify: tc.Object.verifier(t), frames: b.pollFrames, skipPercent: statusSkipPercent(), docs: b.docs, redis: b.redis, stage: "dev", release: b.releaseHint("dev"), retired: true}}
	if strings.HasPrefix(tc.Name, "deadline-read") {
		ports.Polled = func(bool) { time.Sleep(1100 * time.Millisecond) }
	}
	u, err := synchttp.StatusPollUnit(ports)
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, u, deps).Handler(), httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/sync-local-files/"+tc.Path, nil)
}
