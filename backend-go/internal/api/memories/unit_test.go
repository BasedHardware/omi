package memories_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type missingReview struct {
	t *testing.T
}

func (m missingReview) ReviewDetail(_ context.Context, call apix.Call, id string) (map[string]any, error) {
	if uid := call.Tenant(); uid != "uid-test-review" || id != "sample" {
		m.t.Errorf("tenant = %q, review = %q", uid, id)
	}
	return nil, memories.ErrReviewNotFound
}

func TestReviewDetailNotFound(t *testing.T) {
	u := memories.Unit(missingReview{t})
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v3/memories/review-queue/sample", nil)
	req.Header.Set("Authorization", apitest.Bearer("uid-test-review"))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusNotFound || rec.Body.String() != "{\"detail\":\"Review item not found\"}" {
		t.Fatalf("status %d, body %s", rec.Code, rec.Body.String())
	}
}
