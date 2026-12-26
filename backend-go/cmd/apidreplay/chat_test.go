package apidreplay

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/identitytoolkit/v1"
	"google.golang.org/api/option"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

func TestChatSessionsPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-sessions", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
		store := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), &codec)
		return chatsessions.Unit(store, store)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestChatDataPython(t *testing.T) {
	records := pythonRecords(t)
	mount := func(t *testing.T, e env) apix.Unit {
		t.Helper()
		thumbs := &chatsessionstore.Thumbnails{Cache: chatsessionstore.RedisURLCache{Redis: e.Redis}}
		codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
		store := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), &codec).WithThumbnails(thumbs).WithDeviceResults(e.Redis).WithSharing("", "demo-chat", chatDirectory(t))
		checkChatEvents(t, store)
		return chatsessions.Mobile(store, store, store)
	}
	for _, dir := range []string{"testdata/chat-data", "testdata/chat-device", "testdata/chat-save", "testdata/chat-rating", "testdata/chat-share", "testdata/chat-first", "testdata/chat-blocks"} {
		replay(t, dir, mount, func(deps *apitest.Deps) { deps.RecordsActivity = records })
	}
}

// parity.port_goldens.app.seed_ids draws three UUIDs before calling the route.
func chatIDs() func() string {
	n := 3
	return func() string {
		n++
		sum := sha256.Sum256(fmt.Appendf(nil, "parity-id:7:%d", n))
		id := uuid.UUID(sum[:16])
		id[6] = id[6]&15 | 64
		id[8] = id[8]&63 | 128
		return id.String()
	}
}

// Redis share keys contain a random token rather than the owner's UID.
func chatShareKey(t *testing.T, key string) bool {
	t.Helper()
	return strings.Contains(t.Name(), "/chat-share-") && (key == "chat_share:token" || key == "chat_share:"+strings.ReplaceAll(chatIDs()(), "-", ""))
}

func chatDirectory(t *testing.T) *identitytoolkit.Service {
	t.Helper()
	name := filepath.Base(t.Name())
	if !strings.HasPrefix(name, "chat-share-") {
		return nil
	}
	raw, err := os.ReadFile(filepath.Join("testdata/chat-share", name+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Then struct {
			Effects []struct {
				Path   string `json:"path"`
				Method string `json:"method"`
				Digest string `json:"body_sha256"`
			} `json:"effects"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if int(calls.Add(1)) > len(fixture.Then.Effects) {
			t.Error("unexpected Firebase lookup")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		want := fixture.Then.Effects[0]
		var body map[string][]string
		if decodeErr := json.NewDecoder(r.Body).Decode(&body); decodeErr != nil || len(body["localId"]) != 1 || !strings.HasPrefix(body["localId"][0], caseUID+"-") {
			t.Error("invalid lookup")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		body["localId"][0] = caseUID
		path := "/identitytoolkit.googleapis.com" + strings.Replace(r.URL.Path, "demo-chat", "<project>", 1)
		canonical, marshalErr := json.Marshal(body)
		if marshalErr != nil || path != want.Path || r.Method != want.Method || hashHex(string(canonical)) != want.Digest {
			t.Errorf("Firebase lookup differed from Python: %s %s", r.Method, path)
		}
		w.Header().Set("Content-Type", "application/json")
		if _, writeErr := w.Write([]byte(`{"users":[]}`)); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(func() {
		srv.Close()
		if int(calls.Load()) != len(fixture.Then.Effects) {
			t.Error("Firebase request count differs from Python")
		}
	})
	svc, err := identitytoolkit.NewService(t.Context(), option.WithEndpoint(srv.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return svc
}

func TestChatAttachmentsPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-attachments", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		raw, err := os.ReadFile(filepath.Join("testdata/chat-attachments", filepath.Base(t.Name())+".json"))
		if err != nil {
			t.Fatal(err)
		}
		var fixture struct {
			Given struct {
				Providers []struct {
					Respond struct {
						Status int `json:"status"`
					} `json:"respond"`
				} `json:"providers"`
			} `json:"given"`
			Then struct {
				Effects []struct {
					Path   string `json:"path"`
					Method string `json:"method"`
				} `json:"effects"`
			} `json:"then"`
		}
		if err = json.Unmarshal(raw, &fixture); err != nil {
			t.Fatal(err)
		}
		var count atomic.Int32
		calls := fixture.Then.Effects
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			n := int(count.Add(1)) - 1
			if n >= len(calls) || r.Method != calls[n].Method || r.URL.Path != calls[n].Path || r.ContentLength != 0 {
				t.Errorf("unexpected file request %d: %s %s", n, r.Method, r.URL.Path)
			}
			w.WriteHeader(fixture.Given.Providers[0].Respond.Status)
		}))
		t.Cleanup(func() {
			srv.Close()
			if int(count.Load()) != len(calls) {
				t.Errorf("got %d file requests, Python made %d", count.Load(), len(calls))
			}
		})
		files, err := httpx.New(srv.URL, 0, 30*time.Second, e.Clock)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(files.Close)
		store := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), nil).WithFileCleanup(files, "fixture")
		return chatsessions.Unit(store, store)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestChatThumbnailsPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-thumbs", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		thumbs := &chatsessionstore.Thumbnails{Bucket: "chat-files", Cache: chatsessionstore.RedisURLCache{Redis: e.Redis}, Sign: func(_ context.Context, bucket, path string) (string, error) {
			return "https://fake-gcs.local/" + bucket + "/" + path + "?signed=1", nil
		}}
		codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
		s := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), &codec).WithThumbnails(thumbs)
		if strings.Contains(t.Name(), "/chat-thumbs-mobile-") {
			return chatsessions.Mobile(s, s, s)
		}
		return chatsessions.Unit(s, s)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestChatChannelsPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-channels", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		raw, err := os.ReadFile(filepath.Join("testdata/chat-channels", filepath.Base(t.Name())+".json"))
		if err != nil {
			t.Fatal(err)
		}
		var fixture struct {
			Given struct {
				Env map[string]string `json:"env"`
			} `json:"given"`
		}
		if err := json.Unmarshal(raw, &fixture); err != nil {
			t.Fatal(err)
		}
		s := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), nil).WithChannels(func(name string) (string, bool) { v, ok := fixture.Given.Env[name]; return v, ok })
		return chatsessions.Unit(s, s)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func TestChatLangSmithPython(t *testing.T) {
	records := pythonRecords(t)
	replay(t, "testdata/chat-smith", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		name := filepath.Base(t.Name())
		raw, err := os.ReadFile(filepath.Join("testdata/chat-smith", name+".json"))
		if err != nil {
			t.Fatal(err)
		}
		var fixture struct {
			Then struct {
				Effects []struct {
					Method string `json:"method"`
					Path   string `json:"path"`
					Digest string `json:"body_sha256"`
				} `json:"effects"`
			} `json:"then"`
		}
		if err = json.Unmarshal(raw, &fixture); err != nil {
			t.Fatal(err)
		}
		var digest string
		for _, effect := range fixture.Then.Effects {
			// /info is the Python SDK's transport negotiation.
			if effect.Method == http.MethodGet && effect.Path == "/info" {
				continue
			}
			if digest != "" || effect.Method != http.MethodPost || effect.Path != "/feedback" {
				t.Fatal("unexpected Python feedback request")
			}
			digest = effect.Digest
		}
		var calls atomic.Int32
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			var body json.RawMessage
			if calls.Add(1) != 1 || r.Method != http.MethodPost || r.URL.Path != "/feedback" || r.Header.Get("x-api-key") != "local-test" || json.NewDecoder(r.Body).Decode(&body) != nil || hashHex(string(body)) != digest {
				t.Error("feedback differs from Python")
			}
			if name == "chat-smith-error" {
				w.WriteHeader(http.StatusBadRequest)
			}
		}))
		t.Cleanup(func() {
			server.Close()
			if (calls.Load() == 0) != (digest == "") {
				t.Error("feedback count differs from Python")
			}
		})
		client, err := httpx.New(server.URL, 0, time.Second, e.Clock)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(client.Close)
		s := chatsessionstore.New(e.Docs, e.Clock, chatIDs(), nil).WithLangSmith(client, "local-test")
		return chatsessions.Mobile(s, s, s)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func checkChatEvents(t *testing.T, store *chatsessionstore.Store) {
	t.Helper()
	name := filepath.Base(t.Name())
	if !strings.HasPrefix(name, "chat-save-") {
		return
	}
	raw, err := os.ReadFile(filepath.Join("testdata/chat-save", name+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Then struct {
			Events []map[string]string `json:"chat_events"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &fixture); err != nil || fixture.Then.Events == nil {
		t.Fatalf("missing Python chat events: %v", err)
	}
	registry := prometheus.NewRegistry()
	if err = store.RegisterChatMetrics(registry); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		families, gatherErr := registry.Gather()
		if gatherErr != nil {
			t.Error(gatherErr)
			return
		}
		expected := fixture.Then.Events
		for _, family := range families {
			if family.GetName() != "omi_product_event_total" {
				continue
			}
			for _, metric := range family.GetMetric() {
				labels := map[string]string{}
				for _, label := range metric.GetLabel() {
					labels[label.GetName()] = label.GetValue()
				}
				if len(expected) == 0 || metric.GetCounter().GetValue() != 1 || !maps.Equal(labels, expected[0]) {
					t.Errorf("got product event %v, want %v", labels, expected)
					return
				}
				expected = expected[1:]
			}
		}
		if len(expected) > 0 {
			t.Errorf("missing product events %v", expected)
		}
	})
}

// The SDK's automatic emulator connection bypasses gRPC accounting. Open uses
// the same loopback endpoint explicitly, including the owner gate and activity.
func chatAccounting(t *testing.T, raw []byte) []docstore.Accounting {
	t.Helper()
	if !strings.HasPrefix(t.Name(), "TestChat") {
		return nil
	}
	var fixture struct {
		Then struct {
			Cost struct {
				Reads int `json:"firestore_reads"`
			} `json:"cost"`
		} `json:"then"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	var reads atomic.Int64
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	t.Cleanup(func() { t.Logf("chat reads Python=%d Go=%d", fixture.Then.Cost.Reads, reads.Load()) })
	return []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) {},
	}}
}
