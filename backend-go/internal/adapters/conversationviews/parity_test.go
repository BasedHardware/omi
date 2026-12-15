package conversationviews

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestVisibleOffsetsAndRefill(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	for _, id := range []string{"e", "d", "c", "b", "a"} {
		seedDetail(t, b, id, map[string]any{"deleted": id == "e" || id == "c", "discarded": false})
	}
	for _, tc := range []struct {
		archive bool
		offset  int
		id      string
		advance int
	}{
		{false, 0, "d", 2}, {false, 2, "b", 2}, {true, 1, "b", 1}, {true, 2, "a", 1},
	} {
		p, err := s.List(t.Context(), call, conversations.Filter{IncludeDiscarded: tc.archive, Limit: 1, Offset: tc.offset})
		if err != nil || len(p.Rows) != 1 || p.Rows[0].ID != tc.id || p.Scanned != tc.advance || !p.More {
			t.Errorf("%+v got %+v %v", tc, p, err)
		}
	}
	p, err := s.List(t.Context(), call, conversations.Filter{Limit: 1000})
	if err != nil || len(p.Rows) != 3 || p.More || p.Scanned != 5 {
		t.Errorf("large page %+v %v", p, err)
	}
}

func TestCaptureAndDuplicateVisibility(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "capture", map[string]any{"status": "in_progress", "recording": true, "discarded": false, "folder_id": "work"})
	seedDetail(t, b, "derived", map[string]any{"status": "in_progress", "v3_derived": true, "discarded": false})
	seedDetail(t, b, "duplicate", map[string]any{"dream_duplicate_of": "original", "discarded": false})
	p, err := s.List(t.Context(), call, conversations.Filter{Limit: 10, Statuses: []string{"in_progress"}})
	if err != nil || len(p.Rows) != 1 || p.Rows[0].ID != "capture" || wireObject(t, conversations.Render(p.Rows[0]))["recording"] != true {
		t.Errorf("capture %+v %v", p, err)
	}
	p, err = s.List(t.Context(), call, conversations.Filter{Limit: 10})
	if err != nil || len(p.Rows) != 1 || p.Rows[0].ID != "derived" {
		t.Errorf("default %+v %v", p, err)
	}
	if _, err = s.ReadDetail(t.Context(), call, "duplicate", false); !errors.Is(err, ErrMissing) {
		t.Errorf("duplicate detail %v", err)
	}
	views, err := s.InFolder(t.Context(), call, "work", folders.Page{Limit: 5})
	if err != nil || len(views) != 1 {
		t.Errorf("folder %+v %v", views, err)
	}
	if _, err = b.Raw.Doc("users/"+ownerID+"/conversations/partial").Set(t.Context(), map[string]any{"discarded": false}); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		archive bool
		want    int
	}{{false, 2}, {true, 3}} {
		if n, err := s.Count(t.Context(), call, conversations.Filter{IncludeDiscarded: tc.archive}); err != nil || n != tc.want {
			t.Errorf("archive %v count %d %v", tc.archive, n, err)
		}
	}
}

func TestRevisionAndSpeakerProjection(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "note", map[string]any{"updated_at": "legacy", "transcript_segments": []any{
		map[string]any{"text": "a", "start": 0, "end": 1, "is_user": false, "speaker": "SPEAKER_07", "speaker_identity_status": "ambiguous"},
		map[string]any{"text": "b", "start": 1, "end": 2, "is_user": true, "speaker": "SPEAKER_02", "speaker_id": 0},
	}})
	d, err := s.ReadDetail(t.Context(), call, "note", true)
	if err != nil || d.UpdatedAt.IsZero() || len(d.Segments) != 2 || d.Segments[0].SpeakerID != 7 || d.Segments[0].IdentityStatus != "ambiguous" || d.Segments[1].SpeakerID != 0 {
		t.Errorf("detail %+v %v", d, err)
	}
	p, err := s.List(t.Context(), call, conversations.Filter{Limit: 5, IncludeDiscarded: true})
	if err != nil || len(p.Rows) != 1 || p.Rows[0].UpdatedAt.IsZero() || !p.Rows[0].UpdatedAt.Equal(d.UpdatedAt) {
		t.Errorf("page %+v %v", p, err)
	}
}

func TestLockedAndUnreadableList(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "locked", map[string]any{"is_locked": true, "data_protection_level": "enhanced", "transcript_segments": "secret", "apps_results": []any{map[string]any{"content": "secret"}}})
	f := conversations.Filter{Limit: 5, IncludeDiscarded: true}
	p, err := s.List(t.Context(), call, f)
	if err != nil || len(p.Rows) != 1 || !p.Rows[0].Locked || p.Rows[0].Protection != "enhanced" || len(p.Rows[0].Segments)+len(p.Rows[0].AppResults) != 0 {
		t.Errorf("redaction %+v %v", p, err)
	}
	seedDetail(t, b, "broken", map[string]any{"transcript_segments": map[string]any{"unknown": true}})
	p, err = s.List(t.Context(), call, f)
	if !errors.Is(err, ErrUnsupported) || len(p.Rows) != 0 || p.Scanned != 0 {
		t.Errorf("partial page %+v %v", p, err)
	}
}

func TestLegacyCategory(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "note", map[string]any{"structured": map[string]any{"category": 42, "title": "Kept"}})
	d, err := s.ReadDetail(t.Context(), call, "note", true)
	if err != nil || d.Title != "Kept" || d.Category != nil {
		t.Errorf("detail %+v %v", d, err)
	}
	p, err := s.List(t.Context(), call, conversations.Filter{Limit: 1, IncludeDiscarded: true})
	if err != nil || len(p.Rows) != 1 || p.Rows[0].Title != "Kept" || p.Rows[0].Category != nil {
		t.Errorf("page %+v %v", p, err)
	}
}

func TestScanBoundary(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	w := b.Raw.BulkWriter(t.Context())
	for i := range 502 {
		id := fmt.Sprintf("row-%03d", i)
		_, err := w.Set(b.Raw.Doc("users/"+ownerID+"/conversations/"+id), map[string]any{"created_at": time.Unix(1, 0), "structured": map[string]any{"title": id}, "discarded": false})
		if err != nil {
			t.Fatal(err)
		}
	}
	w.End()
	p, err := s.List(t.Context(), call, conversations.Filter{Limit: 502})
	if err != nil || len(p.Rows) != 502 || p.Rows[500].ID != "row-001" || p.Rows[501].ID != "row-000" {
		t.Errorf("boundary %d %v", len(p.Rows), err)
	}
	p, err = s.List(t.Context(), call, conversations.Filter{Limit: 1, Offset: 501})
	if err != nil || len(p.Rows) != 1 || p.Rows[0].ID != "row-000" {
		t.Errorf("offset %d %v", len(p.Rows), err)
	}
	if n, err := s.Count(t.Context(), call, conversations.Filter{IncludeDiscarded: true}); err != nil || n != 502 {
		t.Errorf("count %d %v", n, err)
	}
}

func TestVisibilityReceipts(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	kit, err := apitest.Mount(conversations.Unit(s, clock.Fixed{T: time.Unix(100, 0)}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	decision := map[string]any{"verdict": "discard", "decided_by": "rule", "reason": "filler_only"}
	for id, fields := range map[string]map[string]any{
		"noise":   {"relevance_decision": decision},
		"star":    {"relevance_decision": decision, "starred": true},
		"active":  {"sync_bridge_pending": map[string]any{"expires_at": 101}},
		"expired": {"sync_bridge_pending": map[string]any{"expires_at": 99.5}},
		"kept":    {"sync_bridge_pending": map[string]any{"expires_at": 101}, "sync_relevance_user_kept": true},
		"window":  {"home_hidden": true},
	} {
		fields["status"] = "completed"
		fields["discarded"] = false
		seedDetail(t, b, id, fields)
	}
	now, home := time.Unix(100, 0), []string{"processing", "completed"}
	lists := map[string]conversations.Filter{
		"?start_date=2026-01-01":         {Now: now, Limit: 100, Statuses: home, HideHome: true, Start: new(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))},
		"?statuses=processing,completed": {Now: now, Limit: 100, Statuses: home, HideHome: true},
		"?include_discarded=true":        {Now: now, Limit: 100, Statuses: home, IncludeDiscarded: true},
	}
	for _, tc := range []struct {
		suffix string
		status int
		size   int
	}{
		{"?start_date=2026-01-01", 200, 3}, {"?statuses=processing,completed", 200, 3}, {"?include_discarded=true", 200, 6}, {"/count", 200, 4}, {"/noise", 404, 0}, {"/active", 404, 0}, {"/expired", 200, 0}, {"/noise?include_discarded=true", 200, 0}, {"/star", 200, 0},
	} {
		code, raw := 200, []byte(nil)
		if filter, ok := lists[tc.suffix]; ok {
			// These list shapes stay on Python; render them as the route would.
			raw, err = json.Marshal(listWire(t, s, ownerID, filter))
			if err != nil {
				t.Fatal(err)
			}
		} else {
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations"+tc.suffix, nil)
			req.Header.Set("Authorization", apitest.Bearer(ownerID))
			res := httptest.NewRecorder()
			kit.Handler().ServeHTTP(res, req)
			code, raw = res.Code, res.Body.Bytes()
		}
		if code != tc.status {
			t.Errorf("%s status %d want %d", tc.suffix, code, tc.status)
			continue
		}
		switch {
		case tc.suffix == "/count":
			var body struct {
				Count int `json:"count"`
			}
			if json.Unmarshal(raw, &body) != nil || body.Count != tc.size {
				t.Errorf("count %s", raw)
			}
		case tc.size > 0:
			var rows []struct {
				ID        string `json:"id"`
				Discarded bool   `json:"discarded"`
			}
			if json.Unmarshal(raw, &rows) != nil || len(rows) != tc.size {
				t.Errorf("%s size %d", tc.suffix, len(rows))
			}
			for _, r := range rows {
				if r.Discarded != (r.ID == "noise") {
					t.Errorf("discard %+v", r)
				}
			}
		case tc.suffix == "/noise?include_discarded=true":
			var row struct {
				Discarded bool `json:"discarded"`
			}
			if json.Unmarshal(raw, &row) != nil || !row.Discarded {
				t.Error("archive lost effective discard")
			}
		}
	}
}
