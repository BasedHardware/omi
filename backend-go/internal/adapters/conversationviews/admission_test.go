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
		for _, suffix := range []string{"", "/clip"} {
			var rows []map[string]any
			if suffix == "" {
				// The default Home list stays on Python; render it as the route would.
				rows = listWire(t, s, ownerID, conversations.Filter{Now: now, Limit: 100, Statuses: []string{"processing", "completed"}, HideHome: true})
			} else {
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
			}
			if len(rows) != 1 {
				t.Fatalf("%s rows %v", suffix, rows)
			}
			row := rows[0]
			if row["transcription_admission"] != tc.admission || row["transcription_wait"] != tc.wait || row["summary_retryable"] != false {
				t.Errorf("%s %s: admission=%v wait=%v retryable=%v", suffix, tc.state, row["transcription_admission"], row["transcription_wait"], row["summary_retryable"])
			}
			if tc.admission == "processing" && (row["status"] != "processing" || suffix == "" && row["home_step"] != "transcribing") {
				t.Errorf("released row: %v", row)
			}
		}
	}
}

func TestAllowanceRequiresUnfinishedCaptureAndUnambiguousJobs(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New("")).WithBatchStage("dev", slog.Default())
	now := time.Unix(1800000000, 0)
	for id, fields := range map[string]map[string]any{
		"titled": {"user_title": "My recording"},
		"landed": {"record_projection_revision": 1},
		"failed": {"record_upload_failed": true, "home_transcription_deadline_at": now.Add(-26 * time.Hour)},
		"mixed":  {},
		"recent": {"episode_transcription_deadline_at": now.Add(-26 * time.Hour), "record_admitted_at": now.Unix() - 60},
	} {
		fields["structured"] = map[string]any{}
		fields["status"], fields["record_lane_owner"], fields["discarded"], fields["record_audio_closed"] = "completed", "batch_live_v1", false, true
		seedDetail(t, b, id, fields)
		if _, err := b.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(t.Context(), map[string]any{
			"owner_id": ownerID, "conversation_id": id, "state": "allowance_held",
			"compute_decision": map[string]any{"outcome": "held", "reason": "allowance_exhausted"},
		}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := b.Raw.Doc("batch_pipeline_dev_jobs/sibling").Set(t.Context(), map[string]any{
		"owner_id": ownerID, "conversation_id": "mixed", "state": "quarantined",
	}); err != nil {
		t.Fatal(err)
	}
	page, err := store.List(t.Context(), apitest.CallForTest(t, ownerID), conversations.Filter{Now: now, Limit: 10})
	if err != nil || len(page.Rows) != 5 {
		t.Fatalf("page: %d rows, %v", len(page.Rows), err)
	}
	for _, d := range page.Rows {
		wire := conversations.Render(d)
		wantHeld := d.ID == "titled" || d.ID == "recent"
		if (wire["transcription_admission"] == "allowance_held") != wantHeld || wire["transcription_wait"] != nil {
			t.Errorf("%s: admission %v, wait %v", d.ID, wire["transcription_admission"], wire["transcription_wait"])
		}
		if d.ID == "titled" && d.Title != "My recording" || d.ID == "recent" && d.Status != "processing" {
			t.Errorf("%s: title %q, status %q", d.ID, d.Title, d.Status)
		}
	}
}
