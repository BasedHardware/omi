package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const batchUnits = "--units=edge,updates,appscatalog,desktop"

func TestBatchManifest(t *testing.T) {
	dump := func(units string) []byte {
		t.Helper()
		var out bytes.Buffer
		if err := run(t.Context(), []string{"--dump-routes", "--mode=read-only", units}, &out, registeredUnits()); err != nil {
			t.Fatal(err)
		}
		return out.Bytes()
	}
	data := dump(batchUnits)
	if !bytes.Equal(data, dump("--units=desktop,appscatalog,updates,edge")) {
		t.Fatal("selection order changed manifest")
	}
	var rows []manifestRoute
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&rows); err != nil {
		t.Fatal(err)
	}
	counts := map[string]int{}
	effects := map[string]int{}
	seen := map[RouteKey]bool{}
	prev := ""
	for _, r := range rows {
		key := RouteKey{r.Method, r.Path}
		sortKey := r.Unit + " " + r.Method + " " + r.Path
		if !r.Mountable || seen[key] || sortKey <= prev {
			t.Fatalf("invalid row %+v", r)
		}
		prev = sortKey
		seen[key] = true
		counts[r.Unit]++
		effects[r.Effect]++
	}
	if len(rows) != 50 || counts["edge"] != 16 || counts["appscatalog"] != 15 || counts["desktop"] != 7 || counts["updates"] != 12 || effects["pure_read"] != 33 || effects["read_with_cache"] != 17 {
		t.Fatalf("units %v effects %v", counts, effects)
	}
}

func TestBatchRejectsBeforeBoot(t *testing.T) {
	for _, args := range [][]string{{"--mode=read-only"}, {"--mode=read-only", "--units=edge,unknown"}, {"--mode=read-only", "--units=edge", "--allowlist=edge"}, {"--mode=all", batchUnits}} {
		if err := run(t.Context(), args, io.Discard, registeredUnits()); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
	for _, effect := range []apix.Effect{apix.EffectMutation, apix.EffectReadWithCache} {
		reg := registeredUnits()
		r := &reg[0].Declaration.Routes[0]
		r.Policy.Effect = effect
		if effect == apix.EffectMutation {
			reg[0].CacheReads[RouteKey{r.Method, r.Pattern}] = true
		}
		if _, err := reg.resolve(ModeReadOnly, []string{"edge"}); err == nil {
			t.Fatalf("accepted effect %v", effect)
		}
	}
}

func TestBatchHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	t.Setenv("OMI_FLAGS_FIRESTORE_PROJECT", "")
	admin := redistest.Unique(t, "test-")
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
	t.Setenv("OMI_PLUGIN_TRANSPORT_JSON", "")
	ref := bench.Raw.Doc("desktop_update_policy/current")
	t.Setenv("FIRESTORE_PROJECT", strings.Split(ref.Path, "/")[1])
	if _, err = ref.Set(t.Context(), map[string]any{"id": "batch-proof", "active": true, "severity": "banner"}); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	github := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/repos/BasedHardware/omi/releases" || r.Header.Get("Authorization") != "" {
			t.Error("unexpected GitHub request")
			http.Error(w, "", http.StatusBadRequest)
			return
		}
		calls.Add(1)
		w.Header().Set("Content-Type", "application/json")
		if _, writeErr := io.WriteString(w, `[{"tag_name":"Omi_CV1_v3.0.21","draft":false,"prerelease":false,"published_at":"2026-12-01T10:00:00Z","body":"<!-- KEY_VALUE_START\nrelease_firmware_version: v3.0.21\nKEY_VALUE_END -->","assets":[{"name":"cv1-ota.zip","browser_download_url":"https://example.test/cv1-ota.zip"}]}]`); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	defer github.Close()
	b := &batch{githubConfig: githubreleases.Config{Base: github.URL}, namespace: redistest.Unique(t, "apid-")}
	defer func() {
		if e := b.close(); e != nil {
			t.Error(e)
		}
	}()
	opt, err := parseArgs([]string{"--mode=read-only", batchUnits, "--listen=127.0.0.1:0", "--ops-listen=127.0.0.1:0"})
	if err != nil {
		t.Fatal(err)
	}
	s, err := b.server(t.Context(), opt, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)
	go func() { done <- s.Serve(ctx) }()
	defer func() {
		cancel()
		if e := <-done; e != nil {
			t.Error(e)
		}
	}()
	deadline := time.Now().Add(5 * time.Second)
	api, ops := s.Addrs()
	for api == nil || ops == nil {
		if time.Now().After(deadline) {
			t.Fatal("listeners unavailable")
		}
		time.Sleep(time.Millisecond)
		api, ops = s.Addrs()
	}
	base := "http://" + api.String()
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	for _, path := range []string{"/healthz", "/readyz"} {
		apidRequest(t, client, "GET", "http://"+ops.String()+path, "", 200)
	}
	const stable = "/v2/firmware/stable?device_model=Omi+CV+1"
	for _, tc := range []struct{ path, want string }{
		{"/v1/health", `"status":"ok"`}, {"/ready", `"status":"ready"`}, {"/v1/app-categories", "Conversation Analysis"},
		{"/v2/desktop/update-policy", "batch-proof"}, {stable, "v3.0.21"}, {stable, "v3.0.21"},
	} {
		body := apidRequest(t, client, "GET", base+tc.path, "", 200)
		if !bytes.Contains(body, []byte(tc.want)) {
			t.Errorf("%s: %s", tc.path, body)
		}
	}
	if calls.Load() != 1 {
		t.Errorf("GitHub calls %d, want one cache fill", calls.Load())
	}
	uid := redistest.Unique(t, "viewer-")
	const feed = "/v1/proactivity/feed"
	apidRequest(t, client, "GET", base+feed, admin+uid, 200)
	bench.Mark(t, uid, map[string]any{"wipe_status": "running"})
	apidRequest(t, client, "GET", base+feed, admin+uid, 403)
	apidRequest(t, client, "GET", base+"/v1/apps", "", 401)
	apidRequest(t, client, "GET", base+"/v1/candidates/control", "", 404)
	apidRequest(t, client, "POST", base+"/v1/apps", "", 405)
	apidRequest(t, client, "DELETE", base+"/v1/apps/example", "", 405)
}
