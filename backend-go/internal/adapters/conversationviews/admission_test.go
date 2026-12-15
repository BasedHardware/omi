package conversationviews

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestAllowanceAdmissionOnHomeAndDetail(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New("")).WithBatchStage("dev", slog.Default())
	now := time.Unix(1800000000, 0)
	kit, err := apitest.Mount(conversations.Unit(s, clock.Fixed{T: now}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	seedDetail(t, b, "clip", map[string]any{
		"status": "completed", "discarded": false, "record_lane_owner": "batch_sync_v1",
		"structured": map[string]any{"title": "Discussion notes"}, "transcription_admission": "allowance_held",
		"home_transcription_deadline_at": now.Add(-25 * time.Hour),
	})
	job := b.Raw.Doc("batch_pipeline_dev_jobs/unit")
	held := map[string]any{"outcome": "held", "reason": "allowance_exhausted"}
	for _, tc := range []struct {
		owner, state    string
		decision        map[string]any
		admission, wait any
	}{
		{"other", "allowance_held", held, nil, "overdue"},
		{ownerID, "allowance_held", held, "allowance_held", "overdue"},
		{ownerID, "retry", held, "allowance_held", "overdue"},
		{ownerID, "ready", held, nil, "overdue"},
		{ownerID, "allowance_held", map[string]any{"outcome": "held", "reason": "budget_exhausted"}, nil, "overdue"},
		{ownerID, "ready", nil, "processing", nil},
		{ownerID, "dead", held, nil, "overdue"},
	} {
		if _, err := job.Set(t.Context(), map[string]any{"owner_id": tc.owner, "conversation_id": "clip", "state": tc.state, "compute_decision": tc.decision, "available_at": now.Unix()}); err != nil {
			t.Fatal(err)
		}
		for _, suffix := range []string{"/clip"} {
			var rows []map[string]any
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations"+suffix, nil)
			req.Header.Set("Authorization", apitest.Bearer(ownerID))
			res := httptest.NewRecorder()
			kit.Handler().ServeHTTP(res, req)
			if res.Code != http.StatusOK {
				t.Fatalf("%s: %d %s", suffix, res.Code, res.Body.String())
			}
			body := []byte("[" + res.Body.String() + "]")
			if err := json.Unmarshal(body, &rows); err != nil {
				t.Fatalf("rows %s, %v", body, err)
			}
			if len(rows) != 1 {
				t.Fatalf("%s rows %v", suffix, rows)
			}
			row := rows[0]
			if row["transcription_admission"] != tc.admission || row["transcription_wait"] != tc.wait || row["summary_retryable"] != false {
				t.Errorf("%s %s: admission=%v wait=%v retryable=%v", suffix, tc.state, row["transcription_admission"], row["transcription_wait"], row["summary_retryable"])
			}
			if tc.admission == "processing" && row["status"] != "processing" {
				t.Errorf("released row: %v", row)
			}
		}
	}
}
