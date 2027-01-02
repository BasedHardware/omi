package apidreplay

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestTaskRemindersPython(t *testing.T) {
	t.Parallel()
	for _, name := range []string{"candidate-accept-push", "staged-promote-push", "candidate-retry-push", "candidate-accept-edits", "staged-promote-edits"} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := unpackCases(t, name)
			replay(t, dir, func(t *testing.T, e env) apix.Unit {
				t.Helper()
				p := promoter(t, e)
				server := taskServer(t, dir)
				p.Sender = reminderSender(t, server, e)
				p.Items = editAfterCommit(t, e, p.Items)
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
					Path     string   `json:"path"`
					Contains []string `json:"body_contains"`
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
		mu.Lock()
		defer mu.Unlock()
		got = append(got, compact(t, call))
		reply := c.Given.Providers[0].Respond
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
		if strings.HasPrefix(id, "candidate-retry-") {
			// Python reconciles again on receipt replay. Pin the difference until
			// the repeated transport call and the single-send contract agree.
			if len(want) != 1 || len(got) != 0 {
				t.Errorf("replay sends Go=%d Python=%d", len(got), len(want))
			}
			return
		}
		slices.Sort(want)
		slices.Sort(got)
		if !slices.Equal(got, want) {
			t.Errorf("provider calls Go %v, Python %v", got, want)
		}
	})
	return server
}
