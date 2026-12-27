package apidreplay

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type chatVector struct {
	Name      string            `json:"name"`
	Execution string            `json:"execution"`
	Case      json.RawMessage   `json:"case"`
	Status    int               `json:"status"`
	Wire      string            `json:"wire"`
	Calls     []json.RawMessage `json:"calls"`
}

func TestDesktopChat(t *testing.T) {
	host, redis := desktopStores(t)
	var rows []chatVector
	desktopRecording(t, "chat", &rows)
	if len(rows) != 127 {
		t.Fatalf("cases %d", len(rows))
	}
	for _, row := range rows {
		t.Run(row.Name, func(t *testing.T) {
			replayOne(t, host, redis, row.Case, "/v2/chat/completions", row.mount(), nil)
		})
	}
}

func (row chatVector) mount() build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		expected := row.Calls
		var calls atomic.Int32
		var warm atomic.Int32
		stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if warm.Add(-1) >= 0 {
				w.WriteHeader(http.StatusBadGateway)
				return
			}
			index := int(calls.Add(1)) - 1
			valid := r.URL.RequestURI() == "/v1/chat/completions"
			if index >= len(expected) || r.Method != http.MethodPost || !valid {
				t.Error("unexpected gateway call")
				w.WriteHeader(http.StatusInternalServerError)
				return
			}
			var body any
			decoder := json.NewDecoder(r.Body)
			decoder.UseNumber()
			if err := decoder.Decode(&body); err != nil {
				t.Error(err)
			}
			headers := map[string]string{}
			for k := range r.Header {
				name := strings.ToLower(k)
				if strings.HasPrefix(name, "x-omi-") || name == "authorization" || name == "content-type" || name == "x-api-key" || name == "anthropic-version" {
					headers[name] = r.Header.Get(k)
				}
			}
			got := map[string]any{"body": body, "headers": headers}
			var want any
			decoder = json.NewDecoder(bytes.NewReader(expected[index]))
			decoder.UseNumber()
			if err := decoder.Decode(&want); err != nil {
				t.Error(err)
			}
			if !same(t, got, want) {
				t.Errorf("gateway %s, Python %s", compact(t, got), compact(t, want))
			}
			w.WriteHeader(row.Status)
			if _, err := w.Write([]byte(row.Wire)); err != nil {
				t.Error(err)
			}
		}))
		t.Cleanup(func() {
			stub.Close()
			if int(calls.Load()) != len(expected) {
				t.Errorf("calls %d, Python %d", calls.Load(), len(expected))
			}
		})
		gateway, err := chatextrasstore.NewChatGateway(stub.URL, "local-chat", clock.System{})
		if err != nil {
			t.Fatal(err)
		}
		if strings.HasSuffix(row.Name, "circuit") {
			warm.Store(2)
			for range 2 {
				if err := gateway.Run(t.Context(), apitest.CallForTest(t, "warmup"), chatextras.GatewayRequest{}, nil, nil); err == nil {
					t.Fatal("accepted bad gateway")
				}
			}
			if warm.Load() != 0 {
				t.Fatal("wrong failure threshold")
			}
		}
		store := &chatextrasstore.Store{DB: e.Docs, Redis: e.Redis, Clock: e.Clock}
		return chatextras.ManagedChat{Store: store, Gateway: gateway, Billing: usagequotastore.New(e.Docs, e.Clock), NewID: func() (string, error) { return row.Execution, nil }, BYOK: userstail.BYOKHeaders()}.Unit()
	}
}
