package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type desktopVector struct {
	Name     string                    `json:"name"`
	Route    string                    `json:"route"`
	Mode     string                    `json:"mode"`
	Releases int                       `json:"releases"`
	Params   map[string]*string        `json:"params"`
	Pointers map[string]map[string]any `json:"pointers"`
	Want     struct {
		Status int             `json:"status"`
		Detail string          `json:"detail"`
		Text   string          `json:"text"`
		Body   json.RawMessage `json:"body"`
		Digest struct {
			SHA string `json:"sha256"`
		} `json:"digest"`
	} `json:"want"`
}

func readDesktopData(t *testing.T, name string, dest any) {
	t.Helper()
	data, err := os.ReadFile("../../internal/api/updates/rules/testdata/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, dest); err != nil {
		t.Fatal(err)
	}
}

func TestDesktopHTTPVectors(t *testing.T) {
	var v struct {
		Lists   []json.RawMessage `json:"release_sets"`
		Desktop []desktopVector   `json:"desktop"`
	}
	readDesktopData(t, "vectors", &v)
	var headers map[string]string
	readDesktopData(t, "desktop_cache", &headers)
	routes := map[string]string{"appcast": "appcast.xml", "download_latest": "download/latest", "download_beta": "download/beta", "download_windows": "download/windows", "feed": "update-feed/windows"}
	for _, c := range v.Desktop {
		t.Run(c.Name, func(t *testing.T) {
			t.Setenv("DESKTOP_UPDATE_POINTERS_MODE", c.Mode)
			t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", "")
			t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", "")
			q := url.Values{}
			for k, p := range c.Params {
				if p != nil {
					q.Set(k, *p)
				}
			}
			got := desktopHTTP(t, v.Lists[c.Releases], c.Pointers, routes[c.Route]+"?"+q.Encode(), "")
			if got.Code != c.Want.Status || got.Header().Get("Cache-Control") != headers[c.Name] {
				t.Fatalf("HTTP %d %v", got.Code, got.Header())
			}
			switch {
			case c.Want.Text != "":
				if got.Body.String() != c.Want.Text || got.Header().Get("Content-Type") != "application/xml" {
					t.Error("appcast differs")
				}
			case c.Want.Digest.SHA != "":
				if fmt.Sprintf("%x", sha256.Sum256(got.Body.Bytes())) != c.Want.Digest.SHA || got.Header().Get("Content-Type") != "text/html; charset=utf-8" {
					t.Error("landing page differs")
				}
			default:
				want := c.Want.Body
				if c.Want.Detail != "" {
					var err error
					want, err = json.Marshal(map[string]string{"detail": c.Want.Detail})
					if err != nil {
						t.Fatal(err)
					}
				}
				canonical := func(data []byte) string {
					t.Helper()
					var value any
					d := json.NewDecoder(bytes.NewReader(data))
					d.UseNumber()
					if !json.Valid(data) || d.Decode(&value) != nil {
						t.Fatalf("invalid JSON %s", data)
					}
					b, err := json.Marshal(value)
					if err != nil {
						t.Fatal(err)
					}
					return string(b)
				}
				if canonical(got.Body.Bytes()) != canonical(want) || got.Header().Get("Content-Type") != "application/json" {
					t.Fatalf("JSON %s, Python %v", got.Body, want)
				}
			}
		})
	}
}

func TestBridgeMatchesPythonAppcast(t *testing.T) {
	var b struct {
		Lists map[string]json.RawMessage `json:"lists"`
		Cases []struct {
			Stable   int    `json:"stable"`
			Build    string `json:"build"`
			Identity string `json:"identity"`
			Agent    string `json:"agent"`
			SHA      string `json:"sha256"`
		} `json:"cases"`
	}
	readDesktopData(t, "bridge", &b)
	if len(b.Cases) != 32 {
		t.Fatal(len(b.Cases))
	}
	for _, c := range b.Cases {
		t.Run(c.Identity+"-"+c.Agent, func(t *testing.T) {
			t.Setenv("DESKTOP_UPDATE_POINTERS_MODE", "legacy")
			tag := "v0.12.600+12600-macos"
			if c.Build == "" {
				tag = ""
			}
			t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", c.Build)
			t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", tag)
			got := desktopHTTP(t, b.Lists[strconv.Itoa(c.Stable)], nil, "appcast.xml?identity="+c.Identity, c.Agent)
			if got.Code != 200 || got.Header().Get("Cache-Control") != "max-age=300" || fmt.Sprintf("%x", sha256.Sum256(got.Body.Bytes())) != c.SHA {
				t.Errorf("Python appcast differs for %+v", c)
			}
		})
	}
}

func desktopHTTP(t *testing.T, list json.RawMessage, pointers map[string]map[string]any, target, agent string) *httptest.ResponseRecorder {
	t.Helper()
	t.Setenv("GITHUB_TOKEN", "")
	r := redistest.Open(t, os.Getenv)
	ns := redistest.Unique(t, "desktop-http-") + ":"
	cache := func(path string, data []byte) {
		key := "cache:" + base64.StdEncoding.EncodeToString([]byte(ns+path))
		if err := r.SetEX(t.Context(), key, string(data), 5*time.Minute); err != nil {
			t.Fatal(err)
		}
	}
	cache("github_releases_desktop", list)
	for channel, m := range pointers {
		pointer := map[string]any{"platform": "macos", "channel": channel, "release_id": m["release_id"]}
		data, err := json.Marshal(map[string]any{"pointer": pointer, "manifest": m})
		if err != nil {
			t.Fatal(err)
		}
		cache("desktop_update_pointer:macos:"+channel, data)
	}
	return desktopRequest(t, &batch{redis: r, namespace: ns, docs: docstoretest.Open(t).Store}, target, agent)
}
func desktopRequest(t *testing.T, b *batch, target, agent string) *httptest.ResponseRecorder {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		t.Error("unexpected release fetch")
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(server.Close)
	b.githubConfig = githubreleases.Config{Base: server.URL}
	u, err := b.updates()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(b.github.Close)
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/desktop/"+target, nil)
	req.Header.Set("User-Agent", agent)
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, req)
	return got
}

type resolutionCase struct {
	Name                 string
	Stored, Live, Backup *int
	Reply, State         int
}

func TestDesktopResolution(t *testing.T) {
	var cases struct {
		Payloads []map[string]any
		Replies  [][]any
		States   [][2][2]*int
		Cases    []resolutionCase
	}
	var vectors struct {
		Releases []any `json:"release_sets"`
		Pointers struct{ Targets map[string]any }
	}
	readDesktopData(t, "resolution", &cases)
	readDesktopData(t, "vectors", &vectors)
	if len(cases.Cases) != 33 {
		t.Fatal(len(cases.Cases))
	}
	for _, payload := range cases.Payloads {
		if name, ok := payload["manifest"].(string); ok {
			payload["manifest"] = vectors.Pointers.Targets[name]
		}
	}
	t.Setenv("GITHUB_TOKEN", "")
	t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", "")
	t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", "")
	for _, c := range cases.Cases {
		t.Run(c.Name, func(t *testing.T) {
			c.compare(t, cases.Payloads, cases.Replies[c.Reply], cases.States[c.State], vectors.Releases[4])
		})
	}
}

func (c resolutionCase) compare(t *testing.T, payloads []map[string]any, reply []any, state [2][2]*int, releases any) {
	t.Helper()
	parts := strings.Split(c.Name, "/")
	channel := parts[0]
	t.Setenv("DESKTOP_UPDATE_POINTERS_MODE", parts[4])
	db := docstoretest.Open(t)
	if c.Stored != nil {
		seedDesktopPointer(t, db, payloads[*c.Stored], channel)
	}
	r := redistest.Open(t, os.Getenv)
	ns := redistest.Unique(t, "desktop-resolve-") + ":"
	key := func(k string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(ns+k)) }
	cache := func(k string, v any) {
		data, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		if err = r.SetEX(t.Context(), key(k), string(data), 600*time.Second); err != nil {
			t.Fatal(err)
		}
	}
	cache("github_releases_desktop", releases)
	path := "desktop_update_pointer:macos:" + channel
	slots := []string{path, path + ":lkg"}
	for i, p := range []*int{c.Live, c.Backup} {
		if p != nil {
			cache(slots[i], payloads[*p])
		}
	}
	started := time.Now()
	got := desktopRequest(t, &batch{redis: r, namespace: ns, docs: db.Store}, "appcast.xml?identity="+channel, "")
	actual := []any{float64(got.Code), got.Header().Get("Content-Type"), got.Header().Get("Cache-Control"), fmt.Sprintf("%x", sha256.Sum256(got.Body.Bytes()))}
	if !desktopEqual(t, actual, reply) {
		t.Errorf("appcast %v want %v", actual, reply)
	}
	for i, k := range slots {
		raw, ok, err := r.Get(t.Context(), key(k))
		if err != nil || ok != (state[i][0] != nil) {
			t.Fatalf("%s presence %t %v", k, ok, err)
		}
		if !ok {
			continue
		}
		ttl, _, _, err := r.TTL(t.Context(), key(k))
		if err != nil || (ttl-time.Duration(*state[i][1])*time.Second).Abs() > 2*time.Second {
			t.Errorf("%s TTL %v %v", k, ttl, err)
		}
		compareCachedPointer(t, k, started, raw, payloads[*state[i][0]])
	}
}

func desktopStoredFields(fields map[string]any) map[string]any {
	out := make(map[string]any, len(fields))
	for k, v := range fields {
		switch item := v.(type) {
		case float64:
			out[k] = int64(item)
		case map[string]any:
			out[k] = desktopStoredFields(item)
		default:
			out[k] = item
		}
	}
	return out
}

func seedDesktopPointer(t *testing.T, b docstoretest.Bench, payload map[string]any, channel string) {
	t.Helper()
	raw, ok := payload["pointer"].(map[string]any)
	if !ok {
		t.Fatal("missing pointer")
	}
	pointer := desktopStoredFields(raw)
	if stamp, hasTime := pointer["updated_at"].(string); hasTime {
		at, err := time.Parse("2006-01-02 15:04:05Z07:00", stamp)
		if err != nil {
			t.Fatal(err)
		}
		pointer["updated_at"] = at
	}
	write := func(path string, v map[string]any) {
		if _, err := b.Raw.Doc(path).Set(t.Context(), desktopStoredFields(v)); err != nil {
			t.Fatal(err)
		}
	}
	write("desktop_update_channels/macos-"+channel, pointer)
	manifest, ok := payload["manifest"].(map[string]any)
	if !ok {
		t.Fatal("missing manifest")
	}
	id, ok := pointer["release_id"].(string)
	if !ok {
		t.Fatal("missing release ID")
	}
	if id == manifest["release_id"] {
		write("desktop_release_manifests/"+id, manifest)
	}
}

func compareCachedPointer(t *testing.T, key string, started time.Time, raw string, want map[string]any) {
	t.Helper()
	var got map[string]any
	if err := json.Unmarshal([]byte(raw), &got); err != nil {
		t.Fatal(err)
	}
	if text, ok := got["cached_at"].(string); ok {
		at, err := time.Parse(time.RFC3339Nano, text)
		if err != nil || at.Before(started.Add(-time.Second)) || at.After(time.Now()) {
			t.Fatal(text)
		}
		got["cached_at"] = "2026-12-26T03:04:05.125000+00:00"
	}
	for k, v := range want {
		if !desktopEqual(t, got[k], v) {
			t.Errorf("%s %s: %v, Python %v", key, k, got[k], v)
		}
	}
	if len(got) != len(want) {
		t.Error("wrong pointer shape")
	}
}

func desktopEqual(t *testing.T, got, want any) bool {
	t.Helper()
	a, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(a, b)
}

type refreshCase struct {
	Name, Identity string
	Seed           *int
	Response       []any
	Calls          []struct {
		Path          string
		Status, Reply int
	}
	Cache map[string][2]int
}

func TestDesktopRefresh(t *testing.T) {
	var v struct {
		Cases    []refreshCase
		Payloads []any
	}
	readDesktopData(t, "refresh", &v)
	if len(v.Cases) != 50 {
		t.Fatal(len(v.Cases))
	}
	t.Setenv("GITHUB_TOKEN", "")
	t.Setenv("DESKTOP_UPDATE_POINTERS_MODE", "legacy")
	t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD", "12600")
	t.Setenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG", "v0.12.600+12600-macos")
	for _, c := range v.Cases {
		t.Run(c.Identity+"/"+c.Name, func(t *testing.T) { c.replay(t, v.Payloads) })
	}
}

func (c refreshCase) replay(t *testing.T, payloads []any) {
	t.Helper()
	var calls atomic.Int32
	github := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(calls.Add(1)) - 1
		if i >= len(c.Calls) || r.Method != http.MethodGet || r.URL.RequestURI() != c.Calls[i].Path || r.Header.Get("Authorization") != "" {
			t.Errorf("unexpected release request %d %s", i, r.URL)
			w.WriteHeader(http.StatusNotFound)
			return
		}
		reply := c.Calls[i]
		w.WriteHeader(reply.Status)
		if err := json.NewEncoder(w).Encode(payloads[reply.Reply]); err != nil {
			t.Error(err)
		}
	}))
	defer github.Close()
	store := redistest.Open(t, os.Getenv)
	ns := redistest.Unique(t, "desktop-cold-") + ":"
	key := func(path string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(ns+path)) }
	if c.Seed != nil {
		raw, err := json.Marshal(payloads[*c.Seed])
		if err != nil {
			t.Fatal(err)
		}
		if err = store.SetEX(t.Context(), key("github_releases_desktop:lkg"), string(raw), 600*time.Second); err != nil {
			t.Fatal(err)
		}
	}
	b := batch{redis: store, namespace: ns, docs: docstoretest.Open(t).Store, githubConfig: githubreleases.Config{Base: github.URL}}
	unit, err := b.updates()
	if err != nil {
		t.Fatal(err)
	}
	defer b.github.Close()
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for i := range 2 {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/desktop/appcast.xml?identity="+c.Identity, nil)
		req.Header.Set("User-Agent", "Omi/0.12.590 Sparkle/2.9.4")
		got := httptest.NewRecorder()
		kit.Handler().ServeHTTP(got, req)
		result := []any{got.Code, got.Header().Get("Content-Type"), got.Header().Get("Cache-Control"), fmt.Sprintf("%x", sha256.Sum256(got.Body.Bytes()))}
		if !desktopEqual(t, result, c.Response) {
			t.Errorf("request %d: got %v want %v", i, result, c.Response)
		}
		if int(calls.Load()) != len(c.Calls) {
			t.Errorf("request %d: %d GitHub calls, want %d", i, calls.Load(), len(c.Calls))
		}
	}
	for _, path := range []string{"github_releases_desktop", "github_releases_desktop:lkg", "github_release_by_tag:" + os.Getenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG")} {
		value, ok, err := store.Get(t.Context(), key(path))
		want, found := c.Cache[path]
		if err != nil || ok != found {
			t.Fatalf("%s: present %t want %t: %v", path, ok, found, err)
		}
		if !found {
			continue
		}
		var actual any
		if json.Unmarshal([]byte(value), &actual) != nil || !desktopEqual(t, actual, payloads[want[0]]) {
			t.Errorf("%s: cached list differs", path)
		}
		ttl, _, _, err := store.TTL(t.Context(), key(path))
		if err != nil || (ttl-time.Duration(want[1])*time.Second).Abs() > 2*time.Second {
			t.Errorf("%s TTL %v want %ds: %v", path, ttl, want[1], err)
		}
	}
}
