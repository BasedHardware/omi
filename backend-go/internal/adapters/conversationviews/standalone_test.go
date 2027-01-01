package conversationviews

import (
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestStandaloneDisclosure(t *testing.T) {
	for _, key := range []string{"send_blocked_spans", "deleted_spans"} {
		t.Run(key, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			f.store.WithMedia(shareIndexStub(ownerID), nil)
			at := listNow.Add(-time.Hour)
			row, _ := mergedPair(at, "note")
			for _, field := range []string{"merge_target_job_id", "external_data", "v3_derived", "v3_recording_ids"} {
				delete(row, field)
			}
			call := apitest.CallForTest(t, ownerID)
			q := listQuery(listNow)
			q.IncludeTranscript, q.Format = true, "segments"
			for _, end := range []int{0, 1, 4} {
				if end > 0 {
					row[key] = []any{mcpDoc{"start": at, "end": at.Add(time.Duration(end) * time.Second)}}
				}
				f.capture("note", at, row)
				hidden := end == 4
				check := func(name string, body any, err error) {
					t.Helper()
					text := fmt.Sprint(body)
					if err != nil || strings.Contains(text, "private phrase") != (end == 0) || strings.Contains(text, "surviving phrase") == hidden {
						t.Errorf("%s cut=%d: %v %.500s", name, end, err, text)
					}
				}
				shared := httptest.NewRecorder()
				f.kit.Handler().ServeHTTP(shared, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/note/shared", nil))
				for name, res := range map[string]*httptest.ResponseRecorder{"detail": f.detail("note", ""), "shared": shared} {
					if hidden && res.Code != 404 || !hidden && res.Code != 200 {
						t.Errorf("%s cut=%d: %d", name, end, res.Code)
					}
					check(name, res.Body.String(), nil)
				}
				owner, err := f.store.ReadDetail(t.Context(), call, "note", false)
				if hidden {
					if !errors.Is(err, ErrMissing) {
						t.Errorf("owner: %v", err)
					}
				} else {
					check("owner", owner, err)
				}
				home := f.poll("statuses=completed&limit=10")
				if home.Code != 200 {
					t.Fatalf("home %d", home.Code)
				}
				check("home", home.Body.String(), nil)
				page, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 10})
				if err != nil || hidden && len(page) != 0 || !hidden && len(page) != 1 {
					t.Fatalf("folder: %d %v", len(page), err)
				}
				if !hidden {
					check("folder", folderObject(t, page[0]), nil)
				}
				list, err := f.store.MCPList(t.Context(), call, q)
				check("mcp list", list, err)
				detail := q
				detail.ID = "note"
				result, err := f.store.MCPDetail(t.Context(), call, detail)
				if hidden {
					if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 404 {
						t.Errorf("mcp detail %v", err)
					}
				} else {
					check("mcp detail", result, err)
				}
				search := q
				search.Query = "private phrase"
				hits, err := f.store.MCPLiteral(t.Context(), call, search)
				if err != nil || strings.Contains(fmt.Sprint(hits), "private phrase") != (end == 0) {
					t.Errorf("search cut=%d: %v %v", end, hits, err)
				}
			}
		})
	}
}

func TestStandaloneStub(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.seed("conversations/note", mcpDoc{"send_blocked_spans": []any{mcpDoc{"start": listNow, "end": listNow.Add(time.Second)}}})
	if r := f.detail("note", ""); r.Code != 404 {
		t.Fatalf("owner %d %s", r.Code, r.Body)
	}
	q := listQuery(listNow)
	q.ID, q.Format = "note", "segments"
	result, err := f.store.MCPDetail(t.Context(), apitest.CallForTest(t, ownerID), q)
	if err != nil || fmt.Sprint(result["total_segments"]) != "0" {
		t.Fatalf("MCP stub %v %v", result, err)
	}
}

func TestStandaloneOwnerMetadata(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	row := mcpDoc{
		"status": "completed", "source": "omi", "user_title": "Renamed", "has_photos": true,
		"send_blocked_spans":  []any{mcpDoc{"start": at, "end": at.Add(time.Second)}},
		"transcript_segments": []any{mcpDoc{"id": "b", "text": "kept", "start": 1., "end": 2., "speaker": "SPEAKER_00", "is_user": true}},
	}
	f.capture("note", at, row)
	for i, name := range []string{"blocked", "kept"} {
		f.seed("conversations/note/photos/"+name, mcpDoc{"created_at": at.Add(time.Duration(i) * time.Second), "base64": name})
	}
	detail, err := f.store.ReadDetail(t.Context(), apitest.CallForTest(t, ownerID), "note", false)
	if err != nil || detail.Title != "Renamed" || len(detail.Photos) != 1 || detail.Photos[0].Base64 != "kept" {
		t.Fatalf("owner title %q photos %+v: %v", detail.Title, detail.Photos, err)
	}
	delete(row, "transcript_segments")
	f.seed("conversations/note", row)
	q := listQuery(listNow)
	q.ID, q.Format = "note", "segments"
	result, err := f.store.MCPDetail(t.Context(), apitest.CallForTest(t, ownerID), q)
	if err != nil || !strings.Contains(fmt.Sprint(result), "status:completed") || !strings.Contains(fmt.Sprint(result), "source:omi") || strings.Contains(fmt.Sprint(result), "Renamed") {
		t.Fatalf("MCP unread metadata %v %v", result, err)
	}
}

func TestLockedStandaloneLists(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	for _, key := range []string{"send_blocked_spans", "deleted_spans"} {
		f.capture("note", at, mcpDoc{
			"status": "completed", "is_locked": true, "folder_id": "work",
			"structured":          mcpDoc{"title": "private title", "overview": "private notes"},
			"transcript_segments": []any{mcpDoc{"text": "private speech", "start": 0., "end": 1.}, mcpDoc{"text": "other speech", "start": 2., "end": 3.}},
			key:                   []any{mcpDoc{"start": at, "end": at.Add(time.Second)}},
		})
		home := f.poll("statuses=completed&limit=10")
		leaks := func(body string) bool {
			return strings.Contains(body, "private ") || strings.Contains(body, "other speech")
		}
		if home.Code != 200 || !strings.Contains(home.Body.String(), `"is_locked":true`) || leaks(home.Body.String()) {
			t.Fatalf("%s Home %d %s", key, home.Code, home.Body)
		}
		page, err := f.store.InFolder(t.Context(), apitest.CallForTest(t, ownerID), "work", folders.Page{Limit: 10})
		if err != nil || len(page) != 1 || leaks(fmt.Sprint(folderObject(t, page[0]))) {
			t.Fatalf("%s folder %v %v", key, page, err)
		}
	}
}
