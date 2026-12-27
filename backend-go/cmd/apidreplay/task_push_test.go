package apidreplay

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestTaskRemindersPython(t *testing.T) {
	for _, name := range []string{"candidate-accept-push", "staged-promote-push", "candidate-retry-push", "candidate-accept-edits", "staged-promote-edits"} {
		t.Run(name, func(t *testing.T) {
			dir := unpackCases(t, name)
			replay(t, dir, func(t *testing.T, e env) apix.Unit {
				t.Helper()
				p := promoter(t, e)
				server := taskServer(t, dir)
				p.Sender = reminderSender(t, server, e)
				p.Items = editAfterCommit(t, e, p.Items)
				if e.Variables["OMI_PINECONE_ENABLED"] == "true" {
					s := workstreamstore.Intents{Store: workstreamstore.New(e.Docs, e.Clock, nil), Index: &workstreamstore.AssociationIndex{Gateway: server.Client(), Pinecone: server.Client(), GatewayURL: server.URL, IndexURL: server.URL, IndexName: "demo-index"}}
					p.RefreshIndex = s.RefreshIndex
				}
				if strings.HasPrefix(name, "staged-promote-") {
					return stagedtasks.PromotionUnit(p)
				}
				unit := stagedtasks.CreateUnit(p)
				unit.Routes = append(unit.Routes, stagedtasks.AcceptanceRoute(p))
				return unit
			})
		})
	}
}

type reminderObserver struct{}

func (reminderObserver) Notification(pushdfcm.Outcome) {}
func (reminderObserver) Device(string)                 {}

type taskCall struct {
	Method string `json:"method"`
	Path   string `json:"path"`
	Digest string `json:"body_sha256"`
}

func reminderSender(t *testing.T, server *httptest.Server, e env) *pushdfcm.Sender {
	t.Helper()
	sender, err := pushdfcm.New(server.Client(), pushdfcm.FirestoreTokens{Docs: e.Docs}, e.Clock, reminderObserver{}, pushdfcm.Config{Project: "demo-tasks", Endpoint: server.URL})
	if err != nil {
		t.Fatal(err)
	}
	return sender
}

func TestWorkIntentIndexPython(t *testing.T) {
	for _, name := range []string{"work-intents-index", "work-intents-more", "work-intents-extra", "work-intents-edits"} {
		dir := unpackCases(t, name)
		replay(t, dir, func(t *testing.T, e env) apix.Unit {
			t.Helper()
			server := taskServer(t, dir)
			// The partition operation uses the sixth seeded uuid4 in these requests.
			nextID := func() (string, error) {
				sum := sha256.Sum256([]byte("parity-id:7:6"))
				sum[6] = sum[6]&15 | 64
				sum[8] = sum[8]&63 | 128
				return hex.EncodeToString(sum[:16]), nil
			}
			items := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
			s := workstreamstore.Intents{Store: workstreamstore.New(e.Docs, e.Clock, nextID), Items: editAfterCommit(t, e, items.Invalidator())}
			if e.Variables["OMI_PINECONE_ENABLED"] == "true" {
				s.Index = &workstreamstore.AssociationIndex{
					Gateway: server.Client(), Direct: server.Client(), Pinecone: server.Client(),
					GatewayURL: server.URL, DirectURL: server.URL, IndexURL: server.URL, IndexName: "demo-index",
					NewOwnerFamilies: e.Variables["PINECONE_NEW_OWNER_PARTITION_FAMILIES"],
					NewOwnerCutoff:   e.Variables["PINECONE_NEW_OWNER_CUTOFF_ISO"],
				}
				if e.Variables["OMI_LLM_GATEWAY_FEATURE_MODE"] == "direct" {
					s.Index.Gateway = nil
				}
			}
			return workstreams.IntentUnit(s)
		})
	}
}

func taskServer(t *testing.T, dir string) *httptest.Server {
	t.Helper()
	id := filepath.Base(t.Name())
	raw, err := os.ReadFile(filepath.Join(dir, id+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var c struct {
		Given struct {
			Providers []struct {
				Match struct {
					Path     string            `json:"path"`
					Query    map[string]string `json:"query"`
					Contains []string          `json:"body_contains"`
				} `json:"match"`
				Respond struct {
					Status int             `json:"status"`
					JSON   json.RawMessage `json:"json"`
				} `json:"respond"`
			} `json:"providers"`
		} `json:"given"`
		Then struct {
			Effects []taskCall `json:"effects"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}

	var mu sync.Mutex
	got := []string{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var canonical bytes.Buffer
		call := taskCall{Method: r.Method, Path: r.URL.Path}
		if r.Method == http.MethodGet {
			call.Digest = hashHex("")
		} else {
			var payload any
			decoder := json.NewDecoder(r.Body)
			decoder.UseNumber()
			if decodeErr := decoder.Decode(&payload); decodeErr != nil {
				t.Error(decodeErr)
			}
			encoder := json.NewEncoder(&canonical)
			encoder.SetEscapeHTML(false)
			if encodeErr := encoder.Encode(payload); encodeErr != nil {
				t.Error(encodeErr)
			}
			call.Digest = hashHex(strings.TrimSuffix(canonical.String(), "\n"))
		}
		mu.Lock()
		defer mu.Unlock()
		got = append(got, compact(t, call))
		reply := c.Given.Providers[0].Respond
		if r.Method == http.MethodGet {
			i := len(got) - 1
			if i >= len(c.Given.Providers) {
				t.Error("unexpected fetch")
				return
			}
			expected := c.Given.Providers[i].Match.Query
			if len(r.URL.Query()) != len(expected) {
				t.Error("unexpected fetch query")
			}
			for k, v := range expected {
				if !slices.Equal(r.URL.Query()[k], []string{v}) {
					t.Error("fetch query differs", k)
				}
			}
		}
		for _, p := range c.Given.Providers {
			if p.Match.Path == r.URL.Path && !slices.ContainsFunc(p.Match.Contains, func(part string) bool { return !strings.Contains(canonical.String(), part) }) {
				reply = p.Respond
			}
		}
		w.Header().Set("Content-Type", "application/json")
		if reply.Status != 0 {
			w.WriteHeader(reply.Status)
		}
		if _, writeErr := w.Write(reply.JSON); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		want := []string{}
		for _, call := range c.Then.Effects {
			want = append(want, compact(t, call))
		}
		if id == "work-intents-index-retry-enabled" {
			// The disabled retry supplies expect_go. Python also writes the
			// partition route after repeating the embedding and upsert.
			if len(want) != 2 || len(got) != 0 {
				t.Errorf("replay calls Go=%d Python=%d", len(got), len(want))
			}
			return
		}
		if strings.HasPrefix(id, "candidate-retry-") {
			// Python reconciles again on receipt replay. Pin the difference until
			// the repeated transport call and the single-send contract agree.
			if len(want) != 1 || len(got) != 0 {
				t.Errorf("replay sends Go=%d Python=%d", len(got), len(want))
			}
			return
		}
		if !strings.HasPrefix(id, "work-intents-") {
			slices.Sort(want)
			slices.Sort(got)
		}
		if !slices.Equal(got, want) {
			t.Errorf("provider calls Go %v, Python %v", got, want)
		}
	})
	return server
}

// A committed receipt survives an unavailable index. Its retry must neither
// buy another embedding nor repeat the upsert with an unknown outcome.
func TestWorkIntentReplayAfterIndexFailure(t *testing.T) {
	bench := docstoretest.Open(t)
	rdb := redistest.Open(t, os.Getenv)
	owner := redistest.Unique(t, "uid-test-intent-")
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, owner) })
	ctx := t.Context()
	if _, err := bench.Raw.Doc("users/"+owner+"/action_items/task").Set(ctx, map[string]any{"description": "Plan"}); err != nil {
		t.Fatal(err)
	}
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}})
	var embeds, writes atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/embeddings":
			embeds.Add(1)
			if _, err := io.WriteString(w, `{"data":[{"embedding":[0.25]}]}`); err != nil {
				t.Error(err)
			}
		case "/vectors/upsert":
			writes.Add(1)
			w.WriteHeader(http.StatusForbidden)
		default:
			t.Error("unexpected request")
		}
	}))
	defer server.Close()
	clk := clock.System{}
	items := actionitemstore.New(bench.Store, rdb, nil, clk, actionitemstore.Config{})
	store := workstreamstore.Intents{Store: workstreamstore.New(bench.Store, clk, nil), Items: items.Invalidator(), Index: &workstreamstore.AssociationIndex{
		Gateway: server.Client(), Pinecone: server.Client(), GatewayURL: server.URL, IndexURL: server.URL, IndexName: "demo-index",
	}}
	req := workstreams.Intent{TaskID: "task", Key: "same"}
	first, err := store.ResolveIntent(ctx, call, req)
	if err != nil {
		t.Fatal(err)
	}
	again, err := store.ResolveIntent(ctx, call, req)
	if err != nil || again.ID != first.ID || writes.Load() != 1 || embeds.Load() != 1 {
		t.Fatalf("same receipt=%t, writes=%d, embeddings=%d, err=%v", again.ID == first.ID, writes.Load(), embeds.Load(), err)
	}
}
