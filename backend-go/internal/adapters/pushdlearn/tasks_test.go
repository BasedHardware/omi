package pushdlearn

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func probe(t *testing.T, clk clock.Clock, fail int) (*Tasks, func() []cloudtasks.Task) {
	t.Helper()
	var received []cloudtasks.Task
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/v2/projects/demo-proj/locations/us-central1/queues/speaker-learning/tasks" {
			t.Errorf("unexpected enqueue %s %s", r.Method, r.URL.Path)
		}
		var req cloudtasks.CreateTaskRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil || req.Task == nil {
			t.Errorf("decode create request: %v", err)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		received = append(received, *req.Task)
		if len(received) <= fail {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		if _, err := w.Write([]byte("{}")); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := cloudtasks.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	cfg := Config{"demo-proj", "us-central1", "https://backend-sync.example" + path, "speaker@example.iam.gserviceaccount.com"}
	return New(cfg, client, clk, func(string, string) {}), func() []cloudtasks.Task { return received }
}

func TestEach105CreatesAnUnnamedTask(t *testing.T) {
	t.Parallel()
	at := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	tasks, received := probe(t, clock.Fixed{T: at}, 1)
	item := pushd.SpeakerItem{PersonID: "p", ConversationID: "c", SegmentIDs: []string{"s"}}
	for range 2 {
		if err := tasks.Learn(t.Context(), "u", 16000, item); err != nil {
			t.Fatal(err)
		}
	}
	calls := received()
	if len(calls) != 3 {
		t.Fatalf("create attempts: %d", len(calls))
	}
	for _, call := range calls {
		if call.Name != "" || call.DispatchDeadline != "120s" || call.ScheduleTime != at.Add(120*time.Second).Format(time.RFC3339) {
			t.Fatalf("unexpected task metadata: %+v", call)
		}
		h := call.HttpRequest
		if h.OidcToken.Audience != tasks.cfg.Handler || h.OidcToken.ServiceAccountEmail != tasks.cfg.Invoker ||
			h.Url != tasks.cfg.Handler || h.HttpMethod != http.MethodPost {
			t.Fatalf("unexpected target: %+v", h)
		}
		body, err := base64.StdEncoding.DecodeString(h.Body)
		if err != nil || string(body) != `{"v":1,"kind":"learn","uid":"u","conversation_id":"c","person_id":"p","segment_ids":["s"],"sample_rate":16000}` {
			t.Fatalf("unexpected payload: %s (%v)", body, err)
		}
	}
}

type adjustableClock struct{ clock.Fixed }

func TestAppliedProjectionCoalescesOnlyBeforeConfirmedDispatch(t *testing.T) {
	t.Parallel()
	at := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	clk := &adjustableClock{clock.Fixed{T: at}}
	tasks, received := probe(t, clk, 4)
	wake := func(ctx context.Context) error { return tasks.ProjectionApplied(ctx, "u", "c") }
	if err := wake(t.Context()); err == nil || len(received()) != 4 {
		t.Fatalf("expected bounded create failure: %v", err)
	}
	for _, refresh := range []time.Duration{time.Second, 3 * time.Second, 6 * time.Second} {
		clk.T = at.Add(refresh)
		if err := wake(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	calls := received()
	if len(calls) != 6 || calls[4].ScheduleTime != at.Add(6*time.Second).Format(time.RFC3339) ||
		calls[5].ScheduleTime != at.Add(11*time.Second).Format(time.RFC3339) {
		t.Fatalf("expected new wakes at 1s and 6s, got %d creates", len(calls))
	}
	body, err := base64.StdEncoding.DecodeString(calls[5].HttpRequest.Body)
	if err != nil || string(body) != `{"v":1,"kind":"retry","uid":"u","conversation_id":"c"}` {
		t.Fatalf("unexpected retry payload: %s (%v)", body, err)
	}
}
