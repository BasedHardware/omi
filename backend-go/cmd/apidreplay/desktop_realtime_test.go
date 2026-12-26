package apidreplay

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type realtimeEffect struct {
	URL    string `json:"url"`
	Key    string `json:"key"`
	Method string `json:"method"`
	Body   any    `json:"body"`
}

func TestDesktopRealtime(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	redis := redistest.Open(t, os.Getenv)
	var v struct {
		Given   []json.RawMessage  `json:"given"`
		When    []json.RawMessage  `json:"when"`
		Then    []json.RawMessage  `json:"then"`
		Effects [][]realtimeEffect `json:"effects"`
		Rows    []struct {
			ID      string          `json:"id"`
			Given   int             `json:"given"`
			When    int             `json:"when"`
			Then    int             `json:"then"`
			Effects int             `json:"effects"`
			Reply   json.RawMessage `json:"reply"`
			Status  int             `json:"status"`
		} `json:"rows"`
	}
	readDesktopRecording(t, "chatextras/testdata/realtime", &v)
	if len(v.Rows) != 76 {
		t.Fatalf("vectors %d", len(v.Rows))
	}
	for _, row := range v.Rows {
		t.Run(row.ID, func(t *testing.T) {
			raw := []byte(compact(t, map[string]json.RawMessage{"given": v.Given[row.Given], "when": v.When[row.When], "then": v.Then[row.Then]}))
			rt := desktopProvider(t, v.Effects[row.Effects], row.Status, string(row.Reply))
			mount := func(t *testing.T, e env) apix.Unit {
				t.Helper()
				mint := chatextrasstore.Mint{OpenAI: e.Variables["OPENAI_API_KEY"], Gemini: e.Variables["GEMINI_API_KEY"], Transport: rt}
				return chatextras.Realtime(chatextras.Ports{Clock: e.Clock, Store: &chatextrasstore.Store{DB: e.Docs, Clock: e.Clock}, Billing: chatextrasstore.DesktopQuota{Reader: usagequotastore.New(e.Docs, e.Clock)}, Mint: mint, OpenAI: mint.OpenAI != "", Gemini: mint.Gemini != ""})
			}
			replayOne(t, "", host, redis, raw, mount, nil)
		})
	}
}

func desktopProvider(t *testing.T, expected []realtimeEffect, status int, wire string) http.RoundTripper {
	t.Helper()
	var count atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Header.Get("Authorization")
		if key == "" {
			key = r.Header.Get("X-Goog-Api-Key")
		}
		call := realtimeEffect{URL: "https://" + r.Host + r.URL.RequestURI(), Key: key, Method: r.Method}
		if err := json.NewDecoder(r.Body).Decode(&call.Body); err != nil {
			t.Error(err)
		}
		if count.Add(1) != 1 || !same(t, []realtimeEffect{call}, expected) {
			t.Errorf("unexpected call %+v", call)
		}
		w.WriteHeader(status)
		if _, err := io.WriteString(w, wire); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if int(count.Load()) != len(expected) {
			t.Errorf("got %d calls, want %d", count.Load(), len(expected))
		}
	})
	target, err := url.Parse(server.URL)
	if err != nil {
		t.Fatal(err)
	}
	return localEvidence{target}
}
