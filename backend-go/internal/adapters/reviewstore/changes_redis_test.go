package reviewstore_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/viewtest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestChangesChargeOnlyTheirRedisBuckets(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	limiter := redisBucketProbe{client: client}
	owner := redistest.Unique(t, "uid-test-a2-")
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: limiter}
	docs := docstoretest.Open(t)
	changes := reviewstore.NewChanges(docs.Store, clock.System{}, journalTestSecret(), reviewstore.DreamAudience{}, viewtest.Review(journalTestSecret()))
	enabled := apitest.Open(t, review.ChangesUnit(changes, nil, true, true), deps).Handler()
	disabled := apitest.Open(t, review.ChangesUnit(nil, nil, false, false), deps).Handler()
	requestChanges(t, disabled, "/v1/review/changes", owner, 404)
	requestChanges(t, disabled, "/v1/spaces/"+owner+"/changes", owner, 503)
	requestChanges(t, enabled, "/v1/review/changes?cursor=missing", owner, 409)
	requestChanges(t, enabled, "/v1/spaces/another/changes?cursor=oops", owner, 422)
	requestChanges(t, enabled, "/v1/spaces/another/changes", owner, 404)
	for _, tc := range []struct {
		bucket, count string
		window        int64
	}{{"review:read", "1", 3600}, {"spaces:changes", "2", 60}} {
		key := "rl:" + tc.bucket + ":" + owner
		count, err := client.Do(t.Context(), "GET", key)
		if err != nil || count.Str != tc.count {
			t.Fatalf("%s counter = %+v, %v", tc.bucket, count, err)
		}
		ttl, err := client.Do(t.Context(), "TTL", key)
		if err != nil || ttl.Int <= 0 || ttl.Int > tc.window {
			t.Fatalf("%s TTL = %+v, %v", tc.bucket, ttl, err)
		}
	}
}

// redisBucketProbe persists the policy and subject selected by the shell.
type redisBucketProbe struct{ client *redisx.Client }

func (r redisBucketProbe) Take(ctx context.Context, limit apix.RateLimit, subject string) (apix.Count, error) {
	key := "rl:" + limit.Name + ":" + subject
	count, err := r.client.Do(ctx, "INCR", key)
	if err != nil {
		return apix.Count{}, err
	}
	window := int64(limit.Window.Seconds())
	if _, err := r.client.Do(ctx, "EXPIRE", key, strconv.FormatInt(window, 10)); err != nil {
		return apix.Count{}, err
	}
	return apix.Count{Current: count.Int, TTLSeconds: window, Max: int64(limit.Max)}, nil
}

func requestChanges(t *testing.T, handler http.Handler, url, owner string, status int) {
	t.Helper()
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, url, nil)
	request.Header.Set("Authorization", apitest.Bearer(owner))
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, request)
	if rec.Code != status {
		t.Fatalf("%s returned %d: %s, want %d", url, rec.Code, rec.Body, status)
	}
}
