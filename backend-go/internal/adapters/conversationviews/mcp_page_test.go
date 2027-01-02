package conversationviews

import (
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func listCardPair(at time.Time, id string) (mcpDoc, mcpDoc) {
	end := at.Add(4 * time.Second)
	card := mcpDoc{"discarded": false, "status": "completed", "arrival_at": at, "created_at": at,
		"started_at": at, "finished_at": end, "v3_recording_ids": []any{"src-" + id},
		"structured":          mcpDoc{"title": "title", "overview": "summary"},
		"transcript_segments": []any{mcpDoc{"id": "a", "text": "first", "start": 0, "end": 1}}}
	src := mcpDoc{"recording": true, "started_at": at, "finished_at": at.Add(10 * time.Second),
		"claims": []any{mcpDoc{"conversation_id": id, "start": at, "end": end}}}
	return card, src
}

func listQuery(now time.Time) mcpoauth.ReadQuery {
	return mcpoauth.ReadQuery{Now: now, Zone: "UTC", Limit: 1, MaxSegments: 10, MaxChars: 1000}
}

func TestMCPListLineBounds(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	at := time.Now().UTC().Truncate(time.Second).Add(-time.Hour)
	card, src := listCardPair(at, "note")
	card["transcript_segments"] = append(mcpValue[[]any](card["transcript_segments"]), mcpDoc{"id": "b", "text": "second", "start": 3, "end": 7})
	src["deleted_spans"] = []any{mcpDoc{"start": at.Add(5 * time.Second), "end": at.Add(6 * time.Second)}}
	seedDetail(t, b, "note", card)
	seedDetail(t, b, "src-note", src)
	q := listQuery(at.Add(time.Hour))
	detailQuery := q
	detailQuery.ID, detailQuery.Format = "note", "lines"
	detail, err := store.MCPDetail(t.Context(), call, detailQuery)
	body := mcpValue[mcpDoc](detail["conversation"])
	if err != nil || detail["total_segments"] != 1 || !strings.Contains(fmt.Sprint(body["transcript"]), "first") {
		t.Fatalf("detail: %v %v", detail, err)
	}
	for _, ingest := range []*time.Time{nil, &at} {
		for _, speech := range []bool{false, true} {
			q.Ingested, q.IncludeTranscript = ingest, speech
			page, err := store.MCPList(t.Context(), call, q)
			cards := mcpValue[[]mcpDoc](page["conversations"])
			if err != nil || len(cards) != 1 {
				t.Fatalf("list: %v %v", page, err)
			}
			notes := mcpValue[mcpDoc](cards[0]["structured"])
			if notes["title"] != "" || notes["overview"] != "" || strings.Contains(fmt.Sprint(cards[0]["transcript"]), "second") ||
				speech && (cards[0]["total_segments"] != 1 || !strings.Contains(fmt.Sprint(cards[0]["transcript"]), "first")) {
				t.Errorf("unexpected projection: %v", cards[0])
			}
		}
	}
}

func seedListRange(t *testing.T, b docstoretest.Bench, since time.Time, erased bool) {
	t.Helper()
	for i := range 130 {
		id := fmt.Sprintf("card-%03d", i)
		card, src := listCardPair(since.Add(time.Duration(i)*time.Second), id)
		src["v3_audio_erased"] = erased
		seedDetail(t, b, id, card)
		seedDetail(t, b, "src-"+id, src)
	}
}

func TestMCPIngestRefill(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	since := time.Now().UTC().Truncate(time.Second).Add(-time.Hour)
	seedListRange(t, b, since, false)
	q := listQuery(since.Add(time.Hour))
	q.Ingested = &since
	for _, limit := range []int{1, 20, 100} {
		q.Limit, q.IncludeTranscript = limit, limit != 1
		q.Fields = []string{"id"}
		page, err := store.MCPList(t.Context(), call, q)
		cards := mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || len(cards) == 0 || len(cards) > limit || limit <= 20 && len(cards) != limit || cards[0]["id"] != "card-000" || page["has_more"] != true {
			t.Fatalf("limit %d: got %d cards, %v", limit, len(cards), err)
		}
		q.Cursor = mcpValue[string](page["next_cursor"])
		next, err := store.MCPList(t.Context(), call, q)
		rest := mcpValue[[]mcpDoc](next["conversations"])
		if q.Cursor == "" || err != nil || len(rest) == 0 || rest[0]["id"] != fmt.Sprintf("card-%03d", len(cards)) {
			t.Fatalf("resume after %d: %v", len(cards), err)
		}
		if limit == 100 {
			if next["has_more"] != false || next["next_ingested_since"] == nil || len(cards)+len(rest) != 130 {
				t.Fatalf("feed did not finish after %d + %d cards", len(cards), len(rest))
			}
			for i, card := range append(cards, rest...) {
				if card["id"] != fmt.Sprintf("card-%03d", i) || card["total_segments"] != 1 {
					t.Fatalf("card %d: %v", i, card)
				}
			}
		}
		q.Cursor = ""
	}
}

func TestMCPListBudgetResume(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	since := time.Now().UTC().Truncate(time.Second).Add(-time.Hour)
	seedListRange(t, b, since, true)
	seedDetail(t, b, "last", mcpDoc{"created_at": since.Add(-time.Minute), "arrival_at": since.Add(time.Hour), "discarded": false, "status": "completed"})
	for _, ingest := range []*time.Time{nil, &since} {
		q := listQuery(since.Add(time.Hour))
		q.Ingested = ingest
		page, err := store.MCPList(t.Context(), call, q)
		q.Cursor = mcpValue[string](page["next_cursor"])
		if err != nil || q.Cursor == "" || page["has_more"] != true || page["next_ingested_since"] != nil || len(mcpValue[[]mcpDoc](page["conversations"])) != 0 {
			t.Fatalf("first: %v %v", page, err)
		}
		page, err = store.MCPList(t.Context(), call, q)
		cards := mcpValue[[]mcpDoc](page["conversations"])
		if err != nil || page["has_more"] != false || len(cards) != 1 || cards[0]["id"] != "last" {
			t.Fatalf("resume: %v %v", page, err)
		}
	}
}

func TestMCPIngestProcessingPin(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC().Truncate(time.Second)
	arrival, since := now.Add(-10*time.Minute), now.Add(-time.Hour)
	card, src := listCardPair(arrival, "note")
	src["deleted_spans"] = []any{mcpDoc{"start": arrival.Add(2 * time.Second), "end": arrival.Add(3 * time.Second)}}
	seedDetail(t, b, "src-note", src)
	lines := card["transcript_segments"]
	card["status"], card["transcript_segments"] = "processing", []any{}
	seedDetail(t, b, "note", card)
	q := listQuery(now)
	q.Ingested = &since
	page, err := store.MCPList(t.Context(), call, q)
	pin := mcpValue[time.Time](page["next_ingested_since"])
	if err != nil || !pin.Equal(arrival) || len(mcpValue[[]mcpDoc](page["conversations"])) != 0 {
		t.Fatalf("pin: %v %v", page, err)
	}
	card["status"], card["transcript_segments"] = "completed", lines
	seedDetail(t, b, "note", card)
	q.Ingested = &pin
	page, err = store.MCPList(t.Context(), call, q)
	cards := mcpValue[[]mcpDoc](page["conversations"])
	if err != nil || len(cards) != 1 || cards[0]["id"] != "note" {
		t.Fatalf("next poll: %v %v", page, err)
	}
}

func TestMCPListOffsetResume(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC().Truncate(time.Second)
	ids := make([]any, 249)
	for i := range ids {
		ids[i] = fmt.Sprintf("source-%d", i)
	}
	for i, id := range []string{"first", "second", "third"} {
		card := mcpDoc{"created_at": now.Add(-time.Duration(i) * time.Minute), "discarded": false, "status": "completed"}
		if i == 0 {
			card["v3_recording_ids"] = ids
		}
		seedDetail(t, b, id, card)
	}
	q := listQuery(now)
	q.Offset = 2
	page, err := store.MCPList(t.Context(), call, q)
	q.Offset, q.Cursor = 0, mcpValue[string](page["next_cursor"])
	if err != nil || page["has_more"] != true || q.Cursor == "" || len(mcpValue[[]mcpDoc](page["conversations"])) != 0 {
		t.Fatalf("offset: %v %v", page, err)
	}
	page, err = store.MCPList(t.Context(), call, q)
	cards := mcpValue[[]mcpDoc](page["conversations"])
	if err != nil || len(cards) != 1 || cards[0]["id"] != "third" || page["has_more"] != false {
		t.Fatalf("resume: %v %v", page, err)
	}
}

func TestMCPListTranscriptResume(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(strings.Repeat("k", 32)))
	call := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC().Truncate(time.Second)
	since := now.Add(-time.Hour)
	for i, id := range []string{"first", "second"} {
		at := since.Add(time.Duration(i) * time.Minute)
		card, src := listCardPair(at, id)
		card["created_at"] = now.Add(-time.Duration(i) * time.Minute)
		if i == 0 {
			// Six reads including a neighbouring marker. The next row
			// uses the remaining 494 before its transcript can load.
			src["claims"] = append(mcpValue[[]any](src["claims"]), mcpDoc{"conversation_id": "other", "start": at, "end": at.Add(time.Second)})
		} else {
			ids := []any{"src-" + id}
			for j := range 245 {
				ids = append(ids, fmt.Sprintf("other-%d", j))
			}
			card["v3_recording_ids"] = ids
		}
		seedDetail(t, b, id, card)
		seedDetail(t, b, "src-"+id, src)
	}
	// The second row's sources and transcript fit on a fresh page.
	for _, ingest := range []*time.Time{nil, &since} {
		q := listQuery(now)
		q.Limit, q.IncludeTranscript, q.Ingested = 2, true, ingest
		for _, id := range []string{"first", "second"} {
			page, err := store.MCPList(t.Context(), call, q)
			cards := mcpValue[[]mcpDoc](page["conversations"])
			if err != nil || len(cards) != 1 || cards[0]["id"] != id || cards[0]["total_segments"] != 1 || page["has_more"] != (id == "first") {
				t.Fatalf("%s: %v %v", id, page, err)
			}
			q.Cursor = mcpValue[string](page["next_cursor"])
		}
	}
}
