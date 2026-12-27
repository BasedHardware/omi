package taskintegrationsstore_test

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type refreshTransport func(*http.Request) *http.Response

func (fn refreshTransport) RoundTrip(r *http.Request) (*http.Response, error) { return fn(r), nil }

func TestRefreshRechecksSignIn(t *testing.T) {
	for _, tc := range []struct {
		name, id, access string
		status           int
	}{
		{"new sign-in", "new", "later", 401},
		{"parallel refresh", "original", "later", 200},
		{"selection changed", "original", "before", 200},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newFixture(t, nil, nil)
			path := "users/" + uid + "/task_integrations/asana"
			f.seed(path, row{"connected": true, "access_token": "before", "refresh_token": "refresh", "connection_id": "original"})
			calls := 0
			tr := refreshTransport(func(r *http.Request) *http.Response {
				calls++
				body := `{"data":[]}`
				if r.URL.Path == "/-/oauth_token" {
					f.seed(path, row{"connected": true, "access_token": tc.access, "refresh_token": "refresh", "connection_id": tc.id, "project_gid": "chosen"})
					body = `{"access_token":"fresh"}`
				} else {
					expected := tc.access
					if expected == "before" {
						expected = "fresh"
					}
					if r.Header.Get("Authorization") != "Bearer "+expected {
						t.Error("incorrect access token")
					}
				}
				return &http.Response{StatusCode: http.StatusOK, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(body))}
			})
			p := taskintegrationsstore.Providers{Store: taskintegrationsstore.New(f.bench.Store, nil, nil, nil), Clock: clock.Fixed{T: f.now}, Client: &http.Client{Transport: tr}, ClientID: "test", ClientSecret: "test"}
			f.http = apitest.Handler(taskintegrations.AsanaUnit(p), apitest.Deps{Gate: emulatorGate{f.bench.Store}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
			f.call("GET", "/v1/task-integrations/asana/workspaces", nil, nil, tc.status)
			saved := f.get(path)
			if saved["connection_id"] != tc.id || saved["project_gid"] != "chosen" || tc.access == "later" && saved["access_token"] != "later" {
				t.Error("concurrent save changed")
			}
			if tc.status == 401 && calls != 1 || tc.status == 200 && calls != 2 {
				t.Errorf("unexpected provider call count %d", calls)
			}
		})
	}
}

// A directory read can also rotate a token. Losing the caller does not
// revoke the grant, but deletion between admission and the write does.
func TestDirectoryRefreshAfterDisconnect(t *testing.T) {
	for _, tc := range []struct {
		name     string
		deleting bool
		want     string
	}{
		{"active", false, "rotated"},
		{"deleting", true, "old"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newFixture(t, nil, nil)
			path := root + "task_integrations/asana"
			f.seed(path, row{"connected": true, "access_token": "before", "refresh_token": "old"})
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			exchanged := false
			tr := refreshTransport(func(r *http.Request) *http.Response {
				if r.URL.Path != "/-/oauth_token" {
					t.Fatal("directory request after disconnect")
				}
				exchanged = true
				cancel()
				if tc.deleting {
					f.bench.Mark(t, uid, row{"wipe_status": "completed"})
				}
				return &http.Response{StatusCode: http.StatusOK, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(`{"access_token":"fresh","refresh_token":"rotated"}`))}
			})
			provider := taskintegrationsstore.Providers{Store: taskintegrationsstore.New(f.bench.Store, nil, nil, nil), Clock: clock.Fixed{T: f.now}, Client: &http.Client{Transport: tr}, ClientID: "test", ClientSecret: "test"}
			h := apitest.Handler(taskintegrations.AsanaUnit(provider), apitest.Deps{Gate: emulatorGate{f.bench.Store}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
			req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/v1/task-integrations/asana/workspaces", nil)
			req.Header.Set("Authorization", apitest.Bearer(uid))
			h.ServeHTTP(httptest.NewRecorder(), req)
			if !exchanged || f.get(path)["refresh_token"] != tc.want {
				t.Error("refresh did not respect the account deletion fence")
			}
		})
	}
}
