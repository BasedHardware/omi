package conversationviews

import (
	"encoding/json"
	"errors"
	"fmt"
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

func TestCaptureAndDuplicateVisibility(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, b, "capture", map[string]any{"status": "in_progress", "recording": true, "discarded": false, "folder_id": "work"})
	seedDetail(t, b, "derived", map[string]any{"status": "in_progress", "v3_derived": true, "discarded": false})
	seedDetail(t, b, "duplicate", map[string]any{"dream_duplicate_of": "original", "discarded": false})
	if _, err := s.ReadDetail(t.Context(), call, "duplicate", false); !errors.Is(err, ErrMissing) {
		t.Errorf("duplicate detail %v", err)
	}
	views, err := s.InFolder(t.Context(), call, "work", folders.Page{Limit: 5})
	// A raw capture is not a folder conversation, even while recording.
	if err != nil || len(views) != 0 {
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
	for _, tc := range []struct {
		suffix string
		status int
		size   int
	}{
		{"/count", 200, 4}, {"/noise", 404, 0}, {"/active", 404, 0}, {"/expired", 200, 0}, {"/noise?include_discarded=true", 200, 0}, {"/star", 200, 0},
	} {
		code, raw := http.StatusOK, []byte(nil)
		if tc.suffix == "/count" {
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations"+tc.suffix, nil)
			req.Header.Set("Authorization", apitest.Bearer(ownerID))
			res := httptest.NewRecorder()
			kit.Handler().ServeHTTP(res, req)
			code, raw = res.Code, res.Body.Bytes()
		} else {
			// The typed owner view (folders and shares); the detail route reads the components.
			id, query, _ := strings.Cut(strings.TrimPrefix(tc.suffix, "/"), "?")
			var discarded *bool
			if query == "include_discarded=true" {
				discarded = new(true)
			}
			var err error
			if raw, err = ownerView(t, s, id, time.Unix(100, 0), discarded); errors.Is(err, ErrMissing) {
				code = http.StatusNotFound
			} else if err != nil {
				t.Fatal(err)
			}
		}
		if code != tc.status {
			t.Errorf("%s status %d want %d", tc.suffix, code, tc.status)
			continue
		}
		switch tc.suffix {
		case "/count":
			var body struct {
				Count int `json:"count"`
			}
			if json.Unmarshal(raw, &body) != nil || body.Count != tc.size {
				t.Errorf("count %s", raw)
			}
		case "/noise?include_discarded=true":
			var row struct {
				Discarded bool `json:"discarded"`
			}
			if json.Unmarshal(raw, &row) != nil || !row.Discarded {
				t.Error("archive lost effective discard")
			}
		}
	}
}
