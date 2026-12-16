package conversationviews

import (
	"encoding/json"
	"log/slog"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestAllowanceAdmissionOnHomeAndDetail(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New("")).WithBatchStage("dev", slog.Default())
	now := time.Unix(1800000000, 0)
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
		var rows []map[string]any
		raw, err := ownerView(t, s, "clip", now, nil)
		if err != nil {
			t.Fatalf("detail: %v", err)
		}
		body := []byte("[" + string(raw) + "]")
		if err := json.Unmarshal(body, &rows); err != nil {
			t.Fatalf("rows %s, %v", body, err)
		}
		if len(rows) != 1 {
			t.Fatalf("rows %v", rows)
		}
		row := rows[0]
		if row["transcription_admission"] != tc.admission || row["transcription_wait"] != tc.wait || row["summary_retryable"] != false {
			t.Errorf("%s: admission=%v wait=%v retryable=%v", tc.state, row["transcription_admission"], row["transcription_wait"], row["summary_retryable"])
		}
		if tc.admission == "processing" && row["status"] != "processing" {
			t.Errorf("released row: %v", row)
		}
	}
}
