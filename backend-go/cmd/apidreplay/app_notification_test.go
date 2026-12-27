package apidreplay

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestAppNotificationPython(t *testing.T) {
	auth := make(apix.Authenticators)
	replay(t, unpackCases(t, "app-notification"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store := appsstore.New(e.Docs, e.Redis, e.Clock)
		auth[apix.AuthDevAPIKey] = appsstore.AppAuth{Store: store}
		return appscatalog.NotificationUnit(store, appDelivery(t, e), e.Clock, func() string { return "00000000-0000-4000-8000-000000000007" })
	}, func(d *apitest.Deps) { d.Auth = auth; d.Gate = appsstore.AppGate{Gate: d.Gate} })
}

func appDelivery(t *testing.T, e env) appsstore.Delivery {
	t.Helper()
	var mu sync.Mutex
	got := map[string]any{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload map[string]any
		if r.Method != http.MethodPost || r.URL.Path != "/v1/projects/demo-push/messages:send" || json.NewDecoder(r.Body).Decode(&payload) != nil {
			t.Error("invalid push")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		message := asObject(payload["message"])
		token, ok := message["token"].(string)
		if !ok {
			t.Error("missing token")
			return
		}
		mu.Lock()
		defer mu.Unlock()
		if got[token] != nil {
			t.Error("duplicate push")
		}
		payload["lane"] = "fcm"
		got[token] = payload
		if token == "gone" {
			w.WriteHeader(http.StatusNotFound)
			if err := json.NewEncoder(w).Encode(map[string]any{"error": map[string]string{"status": "NOT_FOUND"}}); err != nil {
				t.Error(err)
			}
		} else if asObject(message["notification"])["body"] == "fail" {
			w.WriteHeader(http.StatusServiceUnavailable)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		want := map[string]any{}
		for _, v := range e.Effects {
			item, ok := v.(map[string]any)
			if !ok {
				t.Fatal("invalid push fixture")
			}
			key, valid := asObject(item["message"])["token"].(string)
			if !valid {
				t.Fatal("missing token")
			}
			want[key] = item
		}
		if !same(t, got, want) {
			t.Errorf("push got %s want %s", compact(t, got), compact(t, want))
		}
	})
	client, err := cloudhttp.New(cloudhttp.Config{BaseURL: server.URL, HTTP: server.Client(), Timeout: 5 * time.Second})
	if err != nil {
		t.Fatal(err)
	}
	return appsstore.Delivery{PlainText: pushdfcm.PlainText, Docs: e.Docs, Tokens: pushdfcm.FirestoreTokens{Docs: e.Docs}.Tokens, Clock: e.Clock, Project: "demo-push", Client: client, Token: func(context.Context) (string, error) { return "test", nil }}
}
