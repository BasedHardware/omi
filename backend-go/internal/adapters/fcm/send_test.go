package fcm

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestSend(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/projects/demo/messages:send" || r.Header.Get("Authorization") != "Bearer access" {
			t.Error("wrong destination")
		}
		var payload struct {
			Message struct {
				Token string `json:"token"`
			} `json:"message"`
		}
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			t.Error(err)
		}
		switch payload.Message.Token {
		case "ok":
			http.Error(w, `{"name":"sent"}`, http.StatusOK)
		case "missing-project":
			http.Error(w, `{"error":{"status":"NOT_FOUND"}}`, http.StatusNotFound)
		case "gone":
			http.Error(w, `{"error":{"details":[{"@type":"type.googleapis.com/google.firebase.fcm.v1.FcmError","errorCode":"UNREGISTERED"}]}}`, http.StatusNotFound)
		case "invalid":
			http.Error(w, `{"error":{"status":"INVALID_REGISTRATION_TOKEN"}}`, http.StatusBadRequest)
		case "large":
			http.Error(w, strings.Repeat("x", 65536), http.StatusBadRequest)
		default:
			http.Error(w, `{"error":{"status":"INVALID_ARGUMENT"}}`, http.StatusBadRequest)
		}
	}))
	defer server.Close()
	endpoint := cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: 3 * time.Second}
	s, err := New(endpoint, "demo", func(context.Context) (string, error) { return "access", nil })
	if err != nil {
		t.Fatal(err)
	}
	send := func(ctx context.Context, token string) (usernotifications.PushResult, error) {
		return s.Send(ctx, call, usernotifications.DeviceMessage{Token: token, Title: "hello"})
	}
	if result, e := send(ctx, "ok"); e != nil || result.Name != "sent" {
		t.Fatal(result, e)
	}
	for _, token := range []string{"gone", "invalid"} {
		if result, e := send(ctx, token); e != nil || !result.StaleToken {
			t.Fatal(result, e)
		}
	}
	t.Run("missing project preserves registration", func(t *testing.T) {
		if result, e := send(ctx, "missing-project"); !cloudhttp.Status(e, http.StatusNotFound) || result.StaleToken {
			t.Fatal(result, e)
		}
	})
	if result, e := send(ctx, "bad"); !cloudhttp.Status(e, http.StatusBadRequest) || result.StaleToken {
		t.Fatal(result, e)
	}
	if _, err = send(ctx, "large"); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if _, err = send(stopped, "ok"); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}
