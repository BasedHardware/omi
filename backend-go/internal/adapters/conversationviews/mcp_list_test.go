package conversationviews

import (
	"errors"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestMCPListResume(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC().Truncate(time.Second)
	for i, id := range []string{"first", "hidden", "last"} {
		at := now.Add(-time.Duration(i+1) * time.Minute)
		f := mcpDoc{"discarded": false, "status": "completed", "created_at": at, "arrival_at": at,
			"started_at": at, "finished_at": at.Add(time.Second),
			"transcript_segments": []any{mcpDoc{"id": "s", "text": "line", "start": 0, "end": 1}}}
		if id == "hidden" {
			f["v3_recording_ids"] = []any{"source"}
			seedDetail(t, b, "source", mcpDoc{"recording": true, "v3_audio_erased": true, "started_at": at, "finished_at": at.Add(time.Second)})
		}
		seedDetail(t, b, id, f)
	}
	for _, speech := range []bool{false, true} {
		q := mcpoauth.ReadQuery{Now: now, Zone: "UTC", Limit: 1, IncludeTranscript: speech, MaxSegments: 10, MaxChars: 1000}
		page, err := store.MCPList(t.Context(), call, q)
		cards := mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || len(cards) != 1 || cards[0]["id"] != "first" || page["has_more"] != true {
			t.Fatalf("first page: %v %v", page, err)
		}
		q.Cursor = mcpValue[string](page["next_cursor"])
		scan, _, err := mcpScan(ownerID, &q)
		if err != nil || !strings.HasSuffix(scan.AfterPath, "/hidden") {
			t.Fatalf("resume after %q: %v", scan.AfterPath, err)
		}
		page, err = store.MCPList(t.Context(), call, q)
		cards = mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || len(cards) != 1 || cards[0]["id"] != "last" || page["has_more"] != false {
			t.Fatalf("second page: %v %v", page, err)
		}
		q.Cursor, q.Limit = "", 3
		since := now.Add(-time.Hour)
		q.Ingested = &since
		page, err = store.MCPList(t.Context(), call, q)
		cards = mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || len(cards) != 2 || cards[0]["id"] != "last" || cards[1]["id"] != "first" || page["has_more"] != false {
			t.Fatalf("ingested: %v %v", page, err)
		}
	}
}

func TestMCPListSourceBudget(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	q := mcpoauth.ReadQuery{Now: time.Now(), Zone: "UTC", Limit: 2}
	ids := make([]any, 250)
	for i := range ids {
		ids[i] = "src" + strconv.Itoa(i)
	}
	// One card and its marker leave 498 reads for sources and their markers.
	for _, n := range []int{249, 250} {
		seedDetail(t, b, "note", mcpDoc{"discarded": false, "status": "completed", "v3_recording_ids": ids[:n]})
		page, err := store.MCPList(t.Context(), call, q)
		if n == 249 {
			if err != nil || len(mcpValue[[]mcpDoc](page["conversations"])) != 1 {
				t.Fatalf("at budget: %v %v", page, err)
			}
		} else if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 503 || page != nil {
			t.Fatalf("over budget: %v %v", page, err)
		}
	}
}

func TestMCPListPartialSource(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	at := time.Now().UTC().Truncate(time.Second)
	end := at.Add(4 * time.Second)
	seedDetail(t, b, "note", mcpDoc{"discarded": false, "status": "completed", "started_at": at, "finished_at": end, "v3_recording_ids": []any{"src"},
		"structured":          mcpDoc{"title": "title", "overview": "summary"},
		"transcript_segments": []any{mcpDoc{"start": 0, "end": 1, "text": "first"}, mcpDoc{"start": 2, "end": 3, "text": "second"}}})
	seedDetail(t, b, "src", mcpDoc{"recording": true, "started_at": at, "finished_at": end,
		"claims":        []any{mcpDoc{"conversation_id": "note", "start": at, "end": end}},
		"deleted_spans": []any{mcpDoc{"start": at, "end": at.Add(time.Second)}}})
	for _, speech := range []bool{false, true} {
		q := mcpoauth.ReadQuery{Now: end, Zone: "UTC", Limit: 2, IncludeTranscript: speech, MaxSegments: 10, MaxChars: 1000}
		page, err := store.MCPList(t.Context(), call, q)
		cards := mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || len(cards) != 1 {
			t.Fatalf("page: %v %v", page, err)
		}
		card := cards[0]
		notes := mcpValue[mcpDoc](card["structured"])
		if notes["title"] != "" || notes["overview"] != "" || speech && card["total_segments"] != 1 || !speech && card["transcript"] != nil {
			t.Fatalf("projected card: %v", card)
		}
	}
}
