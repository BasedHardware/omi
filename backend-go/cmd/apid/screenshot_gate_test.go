package main

import (
	"context"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestScreenshotHistory(t *testing.T) {
	d := docstoretest.Open(t)
	b := batch{docs: d.Store}
	b.conversationList.FreeHistory = func(context.Context, apix.Call) (string, bool) {
		return `{"days":30,"audience":"all_free","stage":"hide","starts_on":"2020-01-01","min_version":{"ios":"1.0.0"}}`, true
	}
	u, err := b.frames()
	if err != nil {
		t.Fatal(err)
	}
	k, err := apitest.Mount(u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	old := time.Now().AddDate(-1, 0, 0)
	for path, row := range map[string]rpcDoc{"users/test-owner": {"free_history_notice_at": old, "free_history_starts_at": old}, "users/test-owner/conversations/card": {"id": "card", "created_at": old, "screenshot_sharing_enabled": false}} {
		if _, err := d.Raw.Doc(path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct {
		method, path, body, version string
		status                      int
	}{
		{"GET", "screenshots", "", "1.0.0", 402},
		{"PATCH", "screenshot-sharing", `{"enabled":true}`, "1.0.0", 402},
		{"PATCH", "screenshot-sharing", `{"enabled":false}`, "1.0.0", 200},
		{"GET", "screenshots", "", "0.9.0", 200},
	} {
		r := httptest.NewRequest(tc.method, "/v1/conversations/card/"+tc.path, strings.NewReader(tc.body))
		r.Header.Set("Authorization", apitest.Bearer("test-owner"))
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("X-App-Platform", "ios")
		r.Header.Set("X-App-Version", tc.version)
		w := httptest.NewRecorder()
		k.Handler().ServeHTTP(w, r)
		if w.Code != tc.status || tc.status == 402 && w.Header().Get("X-Omi-Lock-Reason") != "history" {
			t.Errorf("%v: %d %s", tc, w.Code, w.Body.String())
		}
	}
}
