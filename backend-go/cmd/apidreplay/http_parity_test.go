package apidreplay

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

type providerPage struct {
	Status int             `json:"status"`
	JSON   json.RawMessage `json:"json"`
}

type httpCase struct {
	Name    string                    `json:"name"`
	Method  string                    `json:"method"`
	URL     string                    `json:"url"`
	Mode    string                    `json:"mode"`
	Headers map[string]string         `json:"headers"`
	Cache   map[string]int            `json:"cache"`
	Expired bool                      `json:"expired"`
	Docs    map[string]map[string]any `json:"docs"`
	Pages   int                       `json:"pages"`
	Want    struct {
		Status  int               `json:"status"`
		SHA256  string            `json:"sha256"`
		Headers map[string]string `json:"headers"`
		JSON    json.RawMessage   `json:"json"`
	} `json:"want"`
}

// TestUpdateHTTPParity compares the bytes on the wire, including the HTTP server's
// automatic Content-Length and HEAD handling. Only the provider is simulated.
func TestUpdateHTTPParity(t *testing.T) {
	// Frozen HTTP vectors recorded from Python at main 1e43cc178ec1.
	data, err := os.ReadFile("../../internal/api/updates/rules/testdata/http.json")
	if err != nil {
		t.Fatal(err)
	}
	var recording struct {
		Values    []json.RawMessage `json:"values"`
		Responses [][]providerPage  `json:"responses"`
		Cases     []httpCase        `json:"cases"`
	}
	if err = json.Unmarshal(data, &recording); err != nil {
		t.Fatal(err)
	}
	if len(recording.Cases) != 245 {
		t.Fatal("incomplete recording")
	}
	redis := redistest.Open(t, os.Getenv)
	fs := docstoretest.Open(t)
	docs := updatesstore.NewDocuments(fs.Store)
	fixed := clock.Fixed{T: time.Date(2026, 12, 10, 21, 0, 0, 0, time.UTC)}
	for _, c := range recording.Cases {
		t.Run(c.Name, func(t *testing.T) {
			namespace := redistest.Unique(t, "updatesreplay-") + ":"
			for key, index := range c.Cache {
				cacheKey := "cache:" + base64.StdEncoding.EncodeToString([]byte(namespace+key))
				if _, err := redis.Do(t.Context(), "SET", cacheKey, string(recording.Values[index]), "EX", "600"); err != nil {
					t.Fatal(err)
				}
				if c.Expired && strings.HasPrefix(key, "desktop_update_pointer:") {
					if _, err := redis.Do(t.Context(), "EXPIRE", cacheKey, "0"); err != nil {
						t.Fatal(err)
					}
					if _, ok, err := redis.Get(t.Context(), cacheKey); err != nil || ok {
						t.Fatalf("%s should have expired: present=%t err=%v", key, ok, err)
					}
				}
			}
			for path, fields := range c.Docs {
				// Firestore distinguishes integer fields from floating point values.
				integerFields(fields)
				ref := fs.Raw.Doc(path)
				if _, err := ref.Set(t.Context(), fields); err != nil {
					t.Fatal(err)
				}
				defer func() {
					if _, err := ref.Delete(t.Context()); err != nil {
						t.Error(err)
					}
				}()
			}
			github := providerPages(t, fixed, recording.Responses[c.Pages])
			lists, err := updatesstore.NewReleaseLists(redis, github, fixed, namespace, nil)
			if err != nil {
				t.Fatal(err)
			}
			cache, err := updatesstore.NewPointerCache(redis, fixed, namespace, nil)
			if err != nil {
				t.Fatal(err)
			}
			pointers, err := updatesstore.NewPointers(cache, docs)
			if err != nil {
				t.Fatal(err)
			}
			mode := updates.PointersPrimary
			if strings.EqualFold(c.Mode, "legacy") {
				mode = updates.PointersLegacy
			}
			unit, err := updates.Unit(updates.Ports{Registry: docs, Releases: lists, Pointers: pointers, Previews: docs, Policies: docs, Notices: noUpdatesNotice{}, Clock: fixed, Mode: mode})
			if err != nil {
				t.Fatal(err)
			}
			kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
			server := httptest.NewServer(kit.Handler())
			defer server.Close()
			req, err := http.NewRequestWithContext(t.Context(), c.Method, server.URL+c.URL, nil)
			if err != nil {
				t.Fatal(err)
			}
			for k, v := range c.Headers {
				req.Header.Set(k, v)
			}
			client := server.Client()
			client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
			resp, err := client.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if closeErr := resp.Body.Close(); closeErr != nil {
					t.Error(closeErr)
				}
			}()
			body, err := io.ReadAll(resp.Body)
			if err != nil {
				t.Fatal(err)
			}
			if c.Method == http.MethodHead {
				t.Logf("%s Go %d %s length=%s cache=%q body=%d Python %d %v", c.URL, resp.StatusCode, resp.Header.Get("Content-Type"), resp.Header.Get("Content-Length"), resp.Header.Get("Cache-Control"), len(body), c.Want.Status, c.Want.Headers)
				return
			}
			if resp.StatusCode != c.Want.Status {
				t.Errorf("%s status %d want %d", c.URL, resp.StatusCode, c.Want.Status)
			}
			for k, v := range c.Want.Headers {
				if got := resp.Header.Get(k); got != v {
					t.Errorf("%s %s %q want %q", c.URL, k, got, v)
				}
			}
			if got := fmt.Sprintf("%x", sha256.Sum256(body)); got != c.Want.SHA256 {
				if sameUpdatesJSON(t, body, c.Want.JSON) {
					t.Errorf("%s JSON encoding differs, equal values: %s", c.URL, body)
				} else {
					t.Errorf("%s body %.350s (%s), want %s (%s)", c.URL, body, got, c.Want.JSON, c.Want.SHA256)
				}
			}
		})
	}
}

func integerFields(fields map[string]any) {
	for k, v := range fields {
		switch x := v.(type) {
		case float64:
			fields[k] = int64(x)
		case map[string]any:
			integerFields(x)
		}
	}
}

func providerPages(t *testing.T, fixed clock.Fixed, pages []providerPage) *githubreleases.Client {
	t.Helper()
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(calls.Add(1)) - 1
		if len(pages) == 0 {
			t.Error("unexpected cache miss")
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		if i >= len(pages) || r.URL.Query().Get("page") != strconv.Itoa(i+1) || r.Header.Get("Authorization") != "" {
			t.Errorf("unexpected provider request %s", r.URL)
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		page := pages[i]
		w.Header().Set("Content-Type", "application/json")
		if page.Status != 0 {
			w.WriteHeader(page.Status)
		}
		if _, err := w.Write(page.JSON); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if int(calls.Load()) != len(pages) {
			t.Errorf("got %d page requests, want %d", calls.Load(), len(pages))
		}
	})
	gh, err := githubreleases.New(githubreleases.Config{Base: server.URL}, safehttp.NewBreakers(fixed), fixed)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(gh.Close)
	return gh
}
