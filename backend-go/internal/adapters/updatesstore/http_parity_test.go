package updatesstore_test

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"reflect"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

type providerPage struct {
	Status int
	JSON   json.RawMessage
}

type httpCase struct {
	Name, Method, URL, Mode string
	Headers                 map[string]string
	Cache                   map[string]int
	Expired                 bool
	Docs                    map[string]map[string]any
	Pages                   int
	Want                    struct {
		Status  int
		SHA256  string
		Headers map[string]string
		JSON    any
	}
}

// TestUpdateHTTPParity compares the bytes on the wire, including the HTTP server's
// automatic Content-Length and HEAD handling. Only the provider is simulated.
func TestUpdateHTTPParity(t *testing.T) {
	data, err := os.ReadFile("../../api/updates/rules/testdata/http.json")
	if err != nil {
		t.Fatal(err)
	}
	var recording struct {
		Values    []json.RawMessage
		Responses [][]providerPage
		Cases     []httpCase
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
	for _, c := range recording.Cases {
		t.Run(c.Name, func(t *testing.T) {
			b := newBenchOn(t, redis)
			for key, index := range c.Cache {
				b.seed(key, string(recording.Values[index]))
				if c.Expired && strings.HasPrefix(key, "desktop_update_pointer:") {
					if _, err := redis.Do(t.Context(), "EXPIRE", b.key(key), "0"); err != nil {
						t.Fatal(err)
					}
					b.wantAbsent(key)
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
			if pages := recording.Responses[c.Pages]; len(pages) > 0 {
				providerPages(t, b, pages)
			}
			pointers, err := updatesstore.NewPointers(b.pointers, docs)
			if err != nil {
				t.Fatal(err)
			}
			mode := updates.PointersPrimary
			if strings.EqualFold(c.Mode, "legacy") {
				mode = updates.PointersLegacy
			}
			unit, err := updates.Unit(updates.Ports{Registry: docs, Releases: b.lists, Pointers: pointers, Previews: docs, Policies: docs, Notices: noNotice{}, Clock: fixed, Mode: mode})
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
			defer resp.Body.Close()
			body, err := io.ReadAll(resp.Body)
			if err != nil {
				t.Fatal(err)
			}
			if c.Method == "HEAD" {
				t.Logf("%s Go %d %s length=%s cache=%q body=%d Python %d %v", c.URL, resp.StatusCode, resp.Header.Get("Content-Type"), resp.Header.Get("Content-Length"), resp.Header.Get("Cache-Control"), len(body), c.Want.Status, c.Want.Headers)
				return
			}
			if b.github.asks() != 0 {
				t.Error("unexpected cache miss")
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
				var decoded any
				if json.Unmarshal(body, &decoded) == nil && reflect.DeepEqual(decoded, c.Want.JSON) {
					t.Errorf("%s JSON encoding differs, equal values: %s", c.URL, body)
				} else {
					t.Errorf("%s body %.350s (%s), want %v (%s)", c.URL, body, got, c.Want.JSON, c.Want.SHA256)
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

func providerPages(t *testing.T, b *bench, pages []providerPage) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		i := int(calls.Add(1)) - 1
		if i >= len(pages) || r.URL.Query().Get("page") != strconv.Itoa(i+1) || r.Header.Get("Authorization") != "" {
			t.Errorf("unexpected provider request %s", r.URL)
			w.WriteHeader(500)
			return
		}
		page := pages[i]
		w.Header().Set("Content-Type", "application/json")
		if page.Status != 0 {
			w.WriteHeader(page.Status)
		}
		_, _ = w.Write(page.JSON)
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
	b.lists, err = updatesstore.NewReleaseLists(b.redis, gh, fixed, b.namespace, func(_ updates.Feed, e updatesstore.Event) { b.events.add(e) })
	if err != nil {
		t.Fatal(err)
	}
}
