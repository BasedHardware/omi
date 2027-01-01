package conversationviews

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func TestSearchResumesBeforeLargeTranscript(t *testing.T) {
	b := docstoretest.Open(t)
	key := strings.Repeat("s", 32)
	codec := crypt.New(key)
	store := New(b.Store, codec).WithMCPSearchCursor(key, time.Hour)
	c := apitest.CallForTest(t, ownerID)
	q := mcpoauth.ReadQuery{Now: time.Now(), Limit: 10, Query: "needle", Zone: "UTC"}
	seed := func(id string, age time.Duration, data any) {
		seedDetail(t, b, id, mcpDoc{"created_at": q.Now.Add(-age), "status": "completed", "discarded": false, "transcript_segments": data, "data_protection_level": "enhanced"})
	}
	lines := make([]any, 48*96+1)
	for i := range lines {
		lines[i] = mcpDoc{"start": i, "end": i + 1, "text": "word"}
	}
	lines[len(lines)-1] = mcpDoc{"text": "needle", "start": len(lines), "end": len(lines) + 1}
	write, err := transcriptparts.Prepare(codec, ownerID, "big", lines, nil, q.Now)
	if err != nil {
		t.Fatal(err)
	}
	if len(write.Blobs) != 48 {
		t.Fatal("fixture must fill a fresh page")
	}
	for id, blob := range write.Blobs {
		if _, err = b.Raw.Doc("users/"+ownerID+"/conversations/big/transcript_parts/"+id).Set(t.Context(), mcpDoc{"blob": blob}); err != nil {
			t.Fatal(err)
		}
	}
	seed("new", 0, nil)
	seed("big", time.Hour, write.Manifest)
	seed("old", 2*time.Hour, nil)
	first, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || first["examined"] != 1 || first["unreadable"] != 0 || first["complete"] != false {
		t.Fatalf("prefix %v %v", first, err)
	}
	q.Cursor = mcpValue[string](first["next_cursor"])
	second, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || second["examined"] != 1 || second["unreadable"] != 0 || second["complete"] != false || len(mcpValue[[]mcpDoc](second["matches"])) != 1 || second["next_cursor"] == q.Cursor {
		t.Fatalf("resume %v %v", second, err)
	}
	q.Cursor = mcpValue[string](second["next_cursor"])
	last, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || last["complete"] != true || last["examined"] != 1 || last["next_cursor"] != nil {
		t.Fatalf("tail %v %v", last, err)
	}
	seed("huge", -time.Hour, mcpDoc{"format": multipartFormat, "body_codec": transcriptparts.BodyCodec, "parts": make([]any, 49)})
	q.Cursor = ""
	result, err := store.MCPLiteral(t.Context(), c, q)
	if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 503 || result != nil {
		t.Fatalf("no progress %v %v", result, err)
	}
}

func TestSearchPassesUnreadableRows(t *testing.T) {
	b := docstoretest.Open(t)
	key := strings.Repeat("k", 32)
	store := New(b.Store, crypt.New(key)).WithMCPSearchCursor(key, time.Hour)
	c := apitest.CallForTest(t, ownerID)
	q := mcpoauth.ReadQuery{Now: time.Now(), Limit: 1, Query: "needle", Zone: "UTC"}
	for i, fields := range []mcpDoc{
		{"id": "other"},
		{"has_transcript_corrections": true, "transcript_correction_overlay": mcpDoc{"bad": 1}},
		{"has_transcript_corrections": true},
		{"has_transcript_corrections": true, "transcript_correction_overlay": mcpDoc{"source": []any{mcpDoc{"bad": 1}}}},
		{}, {},
	} {
		fields["created_at"] = q.Now.Add(-time.Duration(i) * time.Minute)
		fields["transcript_segments"] = []any{mcpDoc{"text": "needle"}}
		seedDetail(t, b, []string{"id", "bad", "missing", "entry", "new", "old"}[i], fields)
	}
	first, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || first["examined"] != 5 || first["unreadable"] != 4 || first["complete"] != false || first["search_coverage"] != "literal_transcript_scan_partial" {
		t.Fatalf("first %v %v", first, err)
	}
	q.Cursor = mcpValue[string](first["next_cursor"])
	last, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || q.Cursor == "" || last["complete"] != true || last["examined"] != 1 || last["unreadable"] != 0 || len(mcpValue[[]mcpDoc](last["matches"])) != 1 {
		t.Fatalf("resumed %v %v", last, err)
	}
}

func TestSearchChargesSourceChecks(t *testing.T) {
	b := docstoretest.Open(t)
	key := strings.Repeat("k", 32)
	store := New(b.Store, crypt.New(key)).WithMCPSearchCursor(key, time.Hour)
	c := apitest.CallForTest(t, ownerID)
	q := mcpoauth.ReadQuery{Now: time.Now(), Limit: 10, Query: "needle", Zone: "UTC"}
	// Each source needs two reads. With the row and its marker, 24 fit exactly.
	ids := make([]any, 25)
	for i := range ids {
		ids[i] = string(rune('a' + i))
	}
	for _, n := range []int{24, 25} {
		seedDetail(t, b, "note", mcpDoc{"v3_recording_ids": ids[:n], "transcript_segments": []any{mcpDoc{"text": "needle"}}})
		result, err := store.MCPLiteral(t.Context(), c, q)
		if n == 24 {
			if err != nil || result["examined"] != 1 || result["complete"] != false || result["next_cursor"] == nil {
				t.Fatalf("at budget %v %v", result, err)
			}
		} else if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 503 || result != nil {
			t.Fatalf("over budget %v %v", result, err)
		}
	}
}

func TestSearchProjectsScopedAndKeywordSpeech(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	c := apitest.CallForTest(t, ownerID)
	start := time.Now().UTC().Truncate(time.Microsecond)
	end := start.Add(5 * time.Second)
	fields := mcpDoc{"started_at": start, "finished_at": end, "status": "completed", "discarded": false, "v3_recording_ids": []any{"source"},
		"transcript_segments": []any{mcpDoc{"text": "needle", "start": 0, "end": 2}, mcpDoc{"text": "second", "start": 3, "end": 4}}}
	seedDetail(t, b, "note", fields)
	seedDetail(t, b, "source", mcpDoc{"recording": true, "started_at": start, "finished_at": end,
		"claims":        []any{mcpDoc{"conversation_id": "note", "start": start, "end": end}},
		"deleted_spans": []any{mcpDoc{"start": start, "end": start.Add(2 * time.Second)}}})
	q := mcpoauth.ReadQuery{Now: start, ID: "note", Query: "needle", Zone: "UTC", Limit: 10}
	result, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || len(mcpValue[[]mcpDoc](result["matches"])) != 0 {
		t.Fatalf("scoped %v %v", result, err)
	}
	result, err = store.MCPKeywordCards(t.Context(), c, q, []string{"note"})
	cards := mcpValue[[]mcpDoc](result["conversations"])
	if err != nil || len(cards) != 1 || len(mcpValue[[]mcpDoc](cards[0]["match_snippets"])) != 0 || mcpValue[mcpDoc](cards[0]["structured"])["title"] != "" {
		t.Fatalf("keyword %v %v", result, err)
	}
}

func TestSearchHistoryFloor(t *testing.T) {
	b := docstoretest.Open(t)
	key := strings.Repeat("k", 32)
	const rule = `{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}`
	var cfg ListConfig
	freeHistory(rule, true)(&cfg)
	store := New(b.Store, crypt.New(key)).WithMCPSearchCursor(key, time.Hour).WithMCPSearchHistory(cfg.FreeHistory)
	told := listNow.AddDate(0, 0, -7)
	if _, err := b.Raw.Doc("users/"+ownerID).Set(t.Context(), mcpDoc{"subscription": mcpDoc{"plan": "basic", "status": "active"}, "free_history_notice_at": told, "free_history_starts_at": told}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("users/"+ownerID+"/client_devices/ios_00000000").Set(t.Context(), mcpDoc{"platform": "ios", "app_version": "1.0.700+1"}); err != nil {
		t.Fatal(err)
	}
	for i, id := range []string{"recent", "old"} {
		seedDetail(t, b, id, mcpDoc{"created_at": listNow.AddDate(0, 0, -30-i), "transcript_segments": []any{mcpDoc{"text": "needle"}}})
	}
	q := mcpoauth.ReadQuery{Now: listNow, Limit: 10, Query: "needle", Zone: "UTC"}
	result, err := store.MCPLiteral(t.Context(), apitest.CallForTest(t, ownerID), q)
	if err != nil || result["examined"] != 1 || result["complete"] != true || !strings.Contains(mcpValue[string](result["warning"]), "free plan") {
		t.Fatalf("history %v %v", result, err)
	}
}

func TestSearchDisplaysWholeConversation(t *testing.T) {
	lines := []mcpDoc{
		{"speaker_id": int64(5), "text": "before"},
		{"speaker_id": int64(5), "person_id": "p", "person_name": "Sam", "text": "needle"},
		{"speaker_id": int64(5), "text": "needle"},
		{"speaker_id": int64(5), "speaker_id_scope": "episode", "text": "needle"},
		{"speaker_id": int64(99), "text": "needle"},
		{"text": "needle"},
	}
	hits, more := mcpSnippets(lines, "needle", 400)
	if len(hits) != 5 || more {
		t.Fatalf("hits %v", hits)
	}
	for i, want := range []speakerDisplay{{"c0", "Sam"}, {"c0", "Speaker A"}, {"c1", "Speaker B"}, {"c2", "Omi"}, {"c3", "Unknown speaker"}} {
		if hits[i]["speaker_key"] != want.key || hits[i]["speaker_label"] != want.label || hits[i]["text"] != want.label+": needle" {
			t.Errorf("hit %d: %v", i, hits[i])
		}
	}
}

func TestSearchExcerptKeepsOriginalWords(t *testing.T) {
	text := "One " + strings.Repeat("ß ", 500) + "TWO  one " + strings.Repeat("tail ", 200)
	hits, more := mcpSnippets([]mcpDoc{{"text": text}}, "one two", 400)
	if len(hits) != 1 || more || !strings.Contains(mcpValue[string](hits[0]["text"]), "TWO  one") {
		t.Fatalf("excerpt %v", hits)
	}
}

func TestKeywordSearchKeepsDamagedAudioRow(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	c := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC()
	for _, id := range []string{"bad", "good"} {
		fields := mcpDoc{"created_at": now, "status": "completed", "discarded": false, "structured": mcpDoc{"title": "needle"}}
		if id == "bad" {
			fields["audio_files"] = []any{mcpDoc{"chunk_spans": "z1:bad", "chunk_timestamps": []any{1.0}}}
		}
		seedDetail(t, b, id, fields)
	}
	q := mcpoauth.ReadQuery{Now: now, Query: "needle", Zone: "UTC", Limit: 10}
	result, err := store.MCPKeywordCards(t.Context(), c, q, []string{"bad", "good"})
	cards := mcpValue[[]mcpDoc](result["conversations"])
	if err != nil || len(cards) != 2 || cards[0]["audio_files"] != nil {
		t.Fatalf("search dropped a hit or returned private playback metadata: %v", err)
	}
}
