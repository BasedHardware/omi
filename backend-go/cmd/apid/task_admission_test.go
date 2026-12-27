package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func taskProviderEnv(t *testing.T, origin string) {
	t.Helper()
	t.Setenv("FCM_EMULATOR_HOST", strings.TrimPrefix(origin, "http://"))
	t.Setenv("OMI_PINECONE_ENABLED", "true")
	t.Setenv("PINECONE_INDEX_NAME", "demo-index")
	t.Setenv("OMI_LLM_GATEWAY_FEATURE_MODE", "gateway")
	t.Setenv("OMI_LLM_GATEWAY_URL", origin)
	t.Setenv("OMI_LLM_GATEWAY_SERVICE_TOKEN", "test-gateway")
}

func TestTaskProviderAdmission(t *testing.T) {
	taskProviderEnv(t, "http://127.0.0.1:1")
	reg := registeredUnits()
	b := &batch{mode: ModeFull, primary: docstore.Config{Project: "demo-tasks", Emulator: "127.0.0.1:1"}, docs: docstoretest.Open(t).Store, redis: redistest.Open(t, os.Getenv)}
	t.Run("origin", func(t *testing.T) {
		t.Setenv("OMI_LLM_GATEWAY_URL", "http://example.invalid:1234")
		if _, err := b.indexedIntents(); err == nil {
			t.Fatal("accepted remote origin")
		}
	})
	live := &batch{mode: ModeFull, docs: b.docs}
	if _, err := live.indexedIntents(); err == nil {
		t.Fatal("accepted live index")
	}
	values, err := os.ReadFile("../../deploy/apid/values-prod.yaml")
	if err != nil {
		t.Fatal(err)
	}
	files, err := filepath.Glob("../../deploy/apid/routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("production routes: %v", err)
	}
	for _, name := range []string{"candidate-accept", "staged-promote", "work-intents"} {
		units, err := reg.resolve(ModeFull, []string{name})
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(string(values), name) || units[0].Mode != ModeFull || units[0].Reads != nil {
			t.Errorf("%s must be full only and undeployed", name)
		}
		for _, file := range files {
			data, readErr := os.ReadFile(file)
			if readErr != nil {
				t.Fatal(readErr)
			}
			if strings.Contains(string(data), "POST "+units[0].Declaration.Routes[0].Pattern) {
				t.Errorf("%s selected by %s", name, file)
			}
		}
		var required []string
		if name != "work-intents" {
			required = append(required, "FCM_EMULATOR_HOST")
		}
		if name != "staged-promote" {
			required = append(required, "OMI_PINECONE_ENABLED", "PINECONE_INDEX_NAME", "OMI_LLM_GATEWAY_URL", "OMI_LLM_GATEWAY_SERVICE_TOKEN")
		}
		for _, key := range required {
			t.Run(name+"/"+key, func(t *testing.T) {
				t.Setenv(key, "")
				if _, e := units[0].bind(b); e == nil || !strings.Contains(e.Error(), key) {
					t.Fatalf("missing %s: %v", key, e)
				}
			})
		}
	}
}

func TestTaskProviderBindings(t *testing.T) {
	for _, mode := range []string{"gateway", "direct", "off"} {
		t.Run(mode, func(t *testing.T) { checkTaskBindings(t, mode) })
	}
}

func checkTaskBindings(t *testing.T, mode string) {
	t.Helper()
	var sends, embeds, writes atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		var body string
		switch r.URL.Path {
		case "/v1/projects/demo-tasks/messages:send":
			sends.Add(1)
			body = `{"name":"sent"}`
		case "/v1/embeddings":
			if r.Header.Get("Authorization") != "Bearer test-gateway" {
				t.Error("gateway authentication")
			}
			var request struct {
				Model string `json:"model"`
			}
			want := "text-embedding-3-large"
			if mode == "gateway" {
				want = "omi:auto:openai-embeddings"
			}
			if json.NewDecoder(r.Body).Decode(&request) != nil || request.Model != want {
				t.Error("unexpected embedding model")
			}
			embeds.Add(1)
			body = `{"data":[{"embedding":[0.25]}]}`
		case "/vectors/upsert":
			if r.Header.Get("Api-Key") != "test-gateway" {
				t.Error("index authentication")
			}
			writes.Add(1)
			body = `{"upsertedCount":1}`
		default:
			t.Error("unexpected provider path")
		}
		if _, err := fmt.Fprint(w, body); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	taskProviderEnv(t, server.URL)
	t.Setenv("OMI_LLM_GATEWAY_FEATURE_MODE", mode)
	var calls int32 = 1
	if mode == "off" {
		t.Setenv("OMI_PINECONE_ENABLED", "false")
		calls = 0
	}
	bench := docstoretest.Open(t)
	b := &batch{mode: ModeFull, primary: docstore.Config{Project: "demo-tasks", Emulator: "127.0.0.1:1"}, docs: bench.Store, redis: redistest.Open(t, os.Getenv)}
	uid := redistest.Unique(t, "uid-test-bind-")
	now := time.Now().UTC()
	for path, fields := range map[string]map[string]any{
		"fcm_tokens/phone": {"token": "phone-token"},
		"action_items/a":   {"description": "Task"},
		"staged_tasks/b":   {"description": "Staged", "due_at": now},
		"candidates/c": {
			"candidate_id": "c", "account_generation": 0, "capture_confidence": 0.8, "ownership_confidence": 0.9, "created_at": now,
			"idempotency_key": "one", "subject_kind": "task", "proposed_action": "create", "source_surface": "desktop", "status": "pending",
			"evidence_refs": []map[string]string{{"id": "note", "kind": "external", "scope": "canonical"}},
			"task_change":   map[string]any{"description": "Accept", "owner": "unknown", "due_at": now},
		},
	} {
		if _, err := bench.Raw.Doc("users/"+uid+"/"+path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct{ unit, path, body string }{
		{"candidate-accept", "/v1/candidates/c/accept", ""},
		{"staged-promote", "/v1/staged-tasks/promote", ""},
		{"work-intents", "/v1/work-intents", `{"origin":"task","task_id":"a"}`},
	} {
		units, err := registeredUnits().resolve(ModeFull, []string{tc.unit})
		if err != nil {
			t.Fatal(err)
		}
		unit, err := units[0].bind(b)
		if err != nil {
			t.Fatal(err)
		}
		kit, err := apitest.Mount(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
		if err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, tc.path, strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		req.Header.Set("X-Account-Generation", "0")
		req.Header.Set("Idempotency-Key", "one")
		req.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != http.StatusOK {
			t.Fatalf("%s: %d %s", tc.unit, w.Code, w.Body.String())
		}
	}
	if sends.Load() != 2 || embeds.Load() != calls || writes.Load() != calls {
		t.Fatalf("sends=%d embeds=%d writes=%d", sends.Load(), embeds.Load(), writes.Load())
	}
}
