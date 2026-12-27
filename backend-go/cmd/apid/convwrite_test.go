package main

import (
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRecordingActions(t *testing.T) {
	b := docstoretest.Open(t)
	s := livepoll.New(b.Store, nil, clock.System{}, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(string) (string, bool) { return "", false })
	kit := apitest.Open(t, convwrite.Actions(s), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	ctx := t.Context()
	doc := b.Raw.Doc("users/owner/conversations/source")
	result, err := doc.Set(ctx, map[string]any{"recording": true, "id": "source", "created_at": time.Unix(100, 0)})
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range []struct{ method, path string }{
		{"GET", "share-recipients"}, {"GET", "analytics"}, {"PATCH", "title?title=new"}, {"PATCH", "starred?starred=true"}, {"PATCH", "visibility?value=public"}, {"DELETE", "calendar-event"},
	} {
		req := httptest.NewRequestWithContext(ctx, r.method, "/v1/conversations/source/"+r.path, nil)
		req.Header.Set("Authorization", apitest.Bearer("owner"))
		resp := httptest.NewRecorder()
		kit.Handler().ServeHTTP(resp, req)
		if resp.Code != 404 {
			t.Errorf("%s: got %d", r.path, resp.Code)
		}
	}
	after, err := doc.Get(ctx)
	if err != nil || !after.UpdateTime.Equal(result.UpdateTime) {
		t.Fatalf("recording changed: %v", err)
	}
}
