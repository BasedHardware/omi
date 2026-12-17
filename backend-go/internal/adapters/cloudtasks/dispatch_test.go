package cloudtasks

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestDispatch(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	const path = "projects/demo/locations/us/queues/sync/tasks"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v2/"+path || r.Header.Get("Authorization") != "Bearer access" {
			t.Error("bad queue request")
		}
		var in struct {
			Task map[string]any `json:"task"`
		}
		if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
			t.Error(err)
		}
		request, ok := in.Task["httpRequest"].(map[string]any)
		if in.Task["scheduleTime"] != "2026-01-02T03:04:05Z" {
			t.Error("incorrect schedule")
		}
		if !ok || request["body"] != "e30=" || request["httpMethod"] != "POST" || in.Task["dispatchDeadline"] != "1500s" {
			t.Error(in)
		}
		oidc, ok := request["oidcToken"].(map[string]any)
		if !ok || oidc["audience"] != "https://worker.test" || oidc["serviceAccountEmail"] != "sa@test" {
			t.Error(oidc)
		}
		switch in.Task["name"] {
		case path + "/job-s2-d1":
			http.Error(w, `{"name":"`+path+`/job-s2-d1"}`, http.StatusOK)
		case path + "/dup":
			http.Error(w, `{"error":{"status":"ALREADY_EXISTS"}}`, http.StatusConflict)
		case path + "/large":
			http.Error(w, strings.Repeat("x", 65536), http.StatusConflict)
		default:
			w.WriteHeader(http.StatusConflict)
		}
	}))
	defer server.Close()
	d, err := New(Config{
		Endpoint: cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: 3 * time.Second},
		Token:    func(context.Context) (string, error) { return "access", nil },
		Project:  "demo", Location: "us", Queue: "sync",
		Target: "https://worker.test", ServiceAccount: "sa@test",
	})
	if err != nil {
		t.Fatal(err)
	}
	send := func(ctx context.Context, id string) (bool, error) {
		return d.Dispatch(ctx, call, id, []byte("{}"), time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC))
	}
	if ok, e := send(ctx, "job-s2-d1"); !ok || e != nil {
		t.Fatal(ok, e)
	}
	if ok, e := send(ctx, "dup"); ok || e != nil {
		t.Fatal(ok, e)
	}
	if _, err = send(ctx, "conflict"); !cloudhttp.Status(err, http.StatusConflict) {
		t.Fatal(err)
	}
	if _, err = send(ctx, "large"); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if _, err = send(stopped, "dup"); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}
