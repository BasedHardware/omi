package main

import (
	"bytes"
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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type heldGoldens struct {
	Jobs  map[string]map[string]any `json:"jobs"`
	Cases []struct {
		Query  string `json:"query"`
		Status int    `json:"status"`
		Hits   int    `json:"hits"`
		Body   any    `json:"body"`
	} `json:"cases"`
}

func seedHeld(t *testing.T, bench docstoretest.Bench, uid string) heldGoldens {
	t.Helper()
	var g heldGoldens
	data, err := os.ReadFile("testdata/held/python.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &g); err != nil {
		t.Fatal(err)
	}
	hash := func(owner string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(owner))) }
	for id, job := range g.Jobs {
		if job["owner_id"] == "owner" {
			job["owner_id"] = uid
		}
		// Preserve a corrupt index hit for a different owner.
		if job["owner_key"] == hash("owner") {
			job["owner_key"] = hash(uid)
		}
		if _, err = bench.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(t.Context(), job); err != nil {
			t.Fatal(err)
		}
	}
	if _, err = bench.Raw.Doc("batch_pipeline_prod_jobs/elsewhere").Set(t.Context(), g.Jobs["a"]); err != nil {
		t.Fatal(err)
	}
	return g
}

type heldRequest func(string, string, string, int) (*httptest.ResponseRecorder, map[string]int)

func TestHeldManifestHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	rc := redistest.Open(t, os.Getenv)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "dev")
	admin := redistest.Unique(t, "admin-")
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
	t.Setenv("APID_READONLY_ACTIVITY", "off")
	uid := redistest.Unique(t, "held-")
	keys, token := firebaseFixture(t, os.Getenv("FIRESTORE_PROJECT"), uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	g := seedHeld(t, bench, uid)
	tap, proxy := newFirestoreTap(t, os.Getenv("FIRESTORE_EMULATOR_HOST"))
	t.Setenv("FIRESTORE_EMULATOR_HOST", proxy)
	b := &batch{}
	t.Cleanup(func() {
		if e := b.close(); e != nil {
			t.Error(e)
		}
	})
	server, err := b.server(t.Context(), options{mode: ModeReadOnly, names: []string{"synchttp-held-manifest"}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	run := func(query, key, sample string, status int) (*httptest.ResponseRecorder, map[string]int) {
		t.Helper()
		r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, synchttp.HeldPath+query, nil)
		if key != "" {
			r.Header.Set("Authorization", "Bearer "+key)
		}
		r.Header.Set("Origin", "https://untrusted.invalid")
		r.Header.Set("X-Omi-Held-Failures", sample)
		w := httptest.NewRecorder()
		tap.start()
		server.Handler().ServeHTTP(w, r)
		reads := tap.stop()
		if w.Code != status || w.Header().Get("Access-Control-Allow-Origin") != "" {
			t.Fatalf("%q got %d %s, want %d, RPCs %v", query, w.Code, w.Body.String(), status, reads)
		}
		return w, reads
	}
	for _, key := range []string{"", "bad"} {
		if _, reads := run("", key, "", 401); len(reads) != 0 {
			t.Fatal(reads)
		}
	}
	checkHeldPages(t, g, token, run)
	checkHeldTelemetry(t, b, token, run)
	run("?limit=1", admin+uid, "", 200)
	run("/a/audio", token, "", 404)
	// A stale negative in the shell must not let a nonempty page escape.
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
	run("", token, "", 503)
	bench.Mark(t, uid, map[string]any{"wipe_status": "cancelled"})
	counter := "rl:sync:held_local_replay:" + uid
	// A failing INCR must refuse the request, even if only the rate key is broken.
	if _, err = rc.Do(t.Context(), "SET", counter, "unavailable", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, reads := run("", token, "", 503); reads["RunQuery"] != 0 {
		t.Fatal(reads)
	}
	if _, err = rc.Do(t.Context(), "SET", counter, "120", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, reads := run("", token, "", 429); reads["RunQuery"] != 0 {
		t.Fatal(reads)
	}
	deletionmarkercachetest.Mark(t, rc, bench, uid, map[string]any{"wipe_status": "pending"})
	if _, reads := run("", token, "", 403); reads["RunQuery"] != 0 {
		t.Fatal(reads)
	}
}

func checkHeldPages(t *testing.T, g heldGoldens, token string, run heldRequest) {
	t.Helper()
	// Count raw hits, including c, which must never be serialized.
	for i, tc := range g.Cases {
		w, reads := run(tc.Query, token, "", tc.Status)
		var body any
		if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
			t.Fatal(err)
		}
		got, err := json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
		want, err := json.Marshal(tc.Body)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(got, want) {
			t.Errorf("%s got %s, want %v", tc.Query, w.Body.String(), tc.Body)
		}
		expected := map[string]int{}
		if tc.Status == 200 {
			expected["RunQuery"] = 1
			expected["BeginTransaction"] = 1
			expected["Commit"] = 1
			if tc.Hits > 0 {
				expected["query documents"] = tc.Hits
				expected["account_deletions"] = 1
			}
			if i == 0 {
				expected["account_deletions"]++
			}
		}
		if !maps.Equal(reads, expected) {
			t.Errorf("%q actual %v, want %v", tc.Query, reads, expected)
		}
	}
}

func checkHeldTelemetry(t *testing.T, b *batch, token string, run heldRequest) {
	t.Helper()
	run("", token, "1,2,3,4", 200)
	run("?cursor=", token, "8,8,8,8", 200)
	run("", token, "1,2,3,10000", 200)
	families, err := b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]float64{}
	for _, family := range families {
		if family.GetName() == "omi_held_replay_failures_total" {
			for _, m := range family.Metric {
				got[m.Label[0].GetValue()] = m.Counter.GetValue()
			}
		}
	}
	want := map[string]float64{"empty": 1, "invalid": 2, "quarantined": 3, "interrupted": 4}
	if !maps.Equal(got, want) {
		t.Errorf("metrics %v", got)
	}
}
