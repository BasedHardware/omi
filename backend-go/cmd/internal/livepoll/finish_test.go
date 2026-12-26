package livepoll

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// A retry may arrive while Cloud Tasks is still processing the first request.
func TestRetryDuringDispatch(t *testing.T) {
	db := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-test-finish-")
	ctx, cancel := context.WithTimeout(t.Context(), 12*time.Second)
	defer cancel()
	now := time.Now().UTC()
	ref := db.Raw.Doc("users/" + uid + "/conversations/c")
	row := map[string]any{"id": "c", "status": "in_progress", "created_at": now, "started_at": now, "finished_at": now,
		"structured": map[string]any{"title": "Lunch", "overview": "Plan", "emoji": "A", "category": "work"}, "has_content": true}
	if _, err := ref.Set(ctx, row); err != nil {
		t.Fatal(err)
	}
	s := New(db.Store, redis, clock.System{}, crypt.Codec{}, conversationviews.ListConfig{}, "")
	jobID := s.JobID(uid, "c", 1)
	started, release := make(chan struct{}), make(chan struct{}, 1)
	var attempts atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if attempts.Add(1) != 1 {
			t.Error("duplicate dispatch")
			w.WriteHeader(http.StatusConflict)
			return
		}
		close(started)
		var req struct {
			Task struct {
				Name string `json:"name"`
			} `json:"task"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil || !strings.HasSuffix(req.Task.Name, "/listen-finalization-"+jobID+"-1") {
			t.Error("unexpected task name", err)
		}
		select {
		case <-release:
		case <-ctx.Done():
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()
	defer close(release)
	settings := map[string]string{"LISTEN_FINALIZATION_DISPATCH_MODE": "cloud_tasks", "SYNC_TASKS_PROJECT": "demo-admit", "SYNC_TASKS_LOCATION": "us-west1", "LISTEN_FINALIZATION_TASKS_QUEUE": "admit", "LISTEN_FINALIZATION_TASKS_HANDLER_URL": "https://example.invalid/worker", "SYNC_TASKS_INVOKER_SA": "admit@example.invalid"}
	BindDispatch(s, func(k string) string { return settings[k] }, server.URL)
	kit := apitest.Open(t, convwrite.Unit(s, s, s), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
	post := func() *httptest.ResponseRecorder {
		req := httptest.NewRequestWithContext(ctx, "POST", "/v1/conversations/c/finalize", nil)
		req.Header.Set("Authorization", apitest.Bearer(uid))
		out := httptest.NewRecorder()
		kit.Handler().ServeHTTP(out, req)
		return out
	}
	first := make(chan *httptest.ResponseRecorder, 1)
	go func() { first <- post() }()
	select {
	case <-started:
	case out := <-first:
		t.Fatalf("returned %d before dispatch", out.Code)
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	snapshot, err := ref.Get(ctx)
	if err != nil || snapshot.Data()["finalization_job_id"] != jobID {
		t.Fatal("source not committed at dispatch", err)
	}
	job, err := db.Raw.Doc("conversation_finalization_jobs/" + jobID).Get(ctx)
	if err != nil || job.Data()["status"] != "queued" {
		t.Fatal("job not committed at dispatch", err)
	}
	key := "users:" + uid + ":in_progress_memory_id"
	if _, err = redis.Do(ctx, "SET", key, "next", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	second := post()
	release <- struct{}{}
	for _, out := range []*httptest.ResponseRecorder{<-first, second} {
		if out.Code != 200 || !strings.Contains(out.Body.String(), `"status":"processing"`) {
			t.Fatalf("unexpected retry result %d %s", out.Code, out.Body)
		}
	}
	if value, _, getErr := redis.Get(ctx, key); getErr != nil || value != "next" {
		t.Fatal("newer recording pointer was changed", getErr)
	}
	if _, err = redis.Do(ctx, "DEL", key, "people_stats:v1:"+uid+":generation"); err != nil {
		t.Fatal(err)
	}
}
