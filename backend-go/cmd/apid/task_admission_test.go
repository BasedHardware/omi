package main

import (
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
	t.Setenv("OMI_PINECONE_ENABLED", "false")
}

func TestTaskProviderAdmission(t *testing.T) {
	taskProviderEnv(t, "http://127.0.0.1:1")
	reg := registeredUnits()
	b := &batch{mode: ModeFull, primary: docstore.Config{Project: "demo-tasks", Emulator: "127.0.0.1:1"}, docs: docstoretest.Open(t).Store, redis: redistest.Open(t, os.Getenv)}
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
			required = append(required, "OMI_PINECONE_ENABLED")
			t.Run(name+"/index-enabled", func(t *testing.T) {
				for _, value := range []string{"true", "1", " ON ", "yes"} {
					t.Setenv("OMI_PINECONE_ENABLED", value)
					if _, e := units[0].bind(b); e == nil || !strings.Contains(e.Error(), "OMI_PINECONE_ENABLED") {
						t.Fatalf("index enabled with %q: %v", value, e)
					}
				}
			})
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
	var sends atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path != "/v1/projects/demo-tasks/messages:send" {
			t.Error("unexpected provider path")
		}
		sends.Add(1)
		if _, err := fmt.Fprint(w, `{"name":"sent"}`); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	taskProviderEnv(t, server.URL)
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
	if sends.Load() != 2 {
		t.Fatalf("sends=%d, want 2", sends.Load())
	}
}
