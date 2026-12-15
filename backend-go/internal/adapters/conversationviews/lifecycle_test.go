package conversationviews

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestLifecycleFolderKeep(t *testing.T) {
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	for _, verdict := range []string{"keep", "discard"} {
		seedDetail(t, b, verdict, map[string]any{"status": "completed", "folder_id": "work", "discarded": false,
			"relevance_decision": map[string]any{"verdict": verdict, "decided_by": "rule", "reason": "mic_check"}})
	}
	views, err := s.InFolder(t.Context(), call, "work", folders.Page{Limit: 5})
	if err != nil || len(views) != 1 {
		t.Fatalf("folder: %+v %v", views, err)
	}
	if body, ok := views[0].Body.(map[string]any); !ok || body["id"] != "keep" {
		t.Fatalf("folder: %+v %v", views, err)
	}
}

func TestLifecycleOwnerViews(t *testing.T) {
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	now := time.Unix(1800000000, 0).UTC()
	kit, err := apitest.Mount(conversations.Unit(s, clock.Fixed{T: now}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	projection := map[string]any{"schema_version": 1, "transcript_sha256": "41298b187ab27037ff218e6cd7df55f1845a09db58f73a1b9c2fd946cab6441b",
		"structure": map[string]any{"title": "Local notes"}, "provenance": map[string]any{"runtime": "local", "model_id": "test", "device_class": "mac", "generated_at": now}}
	for _, id := range []string{"dead", "retry", "curated", "aged", "local", "stale", "invalid", "ledger", "active", "overdue"} {
		row := map[string]any{"created_at": now, "status": "completed", "discarded": false, "structured": map[string]any{}}
		switch id {
		case "dead", "retry", "curated", "aged":
			row["summary_retryable"] = id != "dead"
			if id != "retry" {
				row["finalization_status"] = "dead_letter"
			}
			if id == "curated" {
				row["starred"] = true
			}
			if id == "aged" {
				row["created_at"] = now.Add(-8 * 24 * time.Hour)
			}
		case "local", "stale", "invalid":
			row["capture_evidence"] = map[string]any{"coverage": "incomplete", "capture_root": "private-marker"}
			text := "hello"
			if id == "stale" {
				text = "edited"
			}
			if id == "invalid" {
				projection["secret"] = "private-marker"
			}
			row["transcript_segments"] = []any{map[string]any{"text": text, "start": 0, "end": 1, "is_user": false}}
			row["client_processing"] = projection
		case "ledger":
			row["capture_evidence"] = map[string]any{"coverage": "incomplete", "proof": "committed_transcript_v1", "lifetime": map[string]any{"complete": true}, "conflicts": 0}
		case "active", "overdue":
			row["record_lane_owner"] = "batch_sync_v1"
			row["home_transcription_deadline_at"] = now.Add(time.Hour)
			if id == "overdue" {
				row["home_transcription_deadline_at"] = now.Add(-25 * time.Hour)
			}
		}
		seedDetail(t, b, id, row)
	}
	for _, path := range []string{"", "/local", "/dead", "/retry", "/active", "/overdue"} {
		var body string
		if path == "" {
			// The default Home list stays on Python; render it as the route would.
			page, marshalErr := json.Marshal(listWire(t, s, ownerID, conversations.Filter{
				Now: now, Limit: 100, Statuses: []string{"processing", "completed"}, HideHome: true,
			}))
			if marshalErr != nil {
				t.Fatal(marshalErr)
			}
			body = string(page)
		} else {
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations"+path, nil)
			req.Header.Set("Authorization", apitest.Bearer(ownerID))
			res := httptest.NewRecorder()
			kit.Handler().ServeHTTP(res, req)
			if res.Code != 200 {
				t.Fatalf("failed response %d", res.Code)
			}
			body = "[" + res.Body.String() + "]"
		}
		if strings.Contains(body, "capture_evidence") || strings.Contains(body, "private-marker") {
			t.Fatalf("%s unsafe response", path)
		}
		want := 10
		if path != "" {
			want = 1
		}
		var rows []map[string]any
		if err := json.Unmarshal([]byte(body), &rows); err != nil || len(rows) != want {
			t.Fatalf("%s rows %d %v", path, len(rows), err)
		}
		for _, r := range rows {
			switch r["id"] {
			case "dead", "retry":
				if path == "" && r["home_step"] != "failed" || r["summary_retryable"] != (r["id"] == "retry") {
					t.Errorf("failure %v", r)
				}
			case "aged":
				if r["home_step"] != "failed" || r["summary_retryable"] != true {
					t.Errorf("aged %v", r)
				}
			case "curated":
				if r["home_step"] != "ready" {
					t.Errorf("curated %v", r)
				}
			case "ledger":
				if r["capture_coverage"] != "mapped" {
					t.Errorf("ledger %v", r)
				}
			case "local", "invalid", "stale":
				note, ok := r["structured"].(map[string]any)
				if !ok || r["capture_coverage"] != "incomplete" || (r["client_processing"] != nil) != (r["id"] == "local") || note["title"] != "" {
					t.Errorf("display %v", r)
				}
			case "active":
				if r["status"] != "processing" || path == "" && r["home_step"] != "transcribing" {
					t.Errorf("active %v", r)
				}
			case "overdue":
				if r["transcription_wait"] != "overdue" || r["summary_retryable"] != false {
					t.Errorf("overdue %v", r)
				}
			}
		}
	}
}
