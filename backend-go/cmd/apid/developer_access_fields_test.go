package main

import (
	"encoding/base64"
	"encoding/json"
	"log/slog"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"
)

// seedDevReads writes one owner's rows for every developer-read route, each beside rows
// Python leaves out of the response: a dismissed person, locked, hidden, deleted, quarantined
// and source-deleted tasks and recaps, and fields no response model declares.
func (c *cardBench) seedDevReads(t *testing.T, owner, summary string) {
	t.Helper()
	at := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	quarantine := map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"}
	recap := func(extra map[string]any) map[string]any {
		row := map[string]any{"id": summary, "date": "2026-01-01", "headline": "Recap", "overview": "Recap overview",
			"day_emoji": "x", "created_at": at, "internal_prompt": "SECRET-PROMPT",
			"stats":            map[string]any{"total_conversations": 1, "stored_memories_created": 9, "internal_cost_usd": 1.5},
			"highlights":       []any{map[string]any{"topic": "T", "summary": "S", "conversation_ids": []any{"live"}, "raw_transcript": "SECRET-NESTED"}},
			"memories_learned": []any{map[string]any{"memory_id": "m", "content": "Learned"}},
		}
		maps.Copy(row, extra)
		return row
	}
	docs := map[string]map[string]any{
		"users/" + owner: {"email": "owner@example.invalid", "stripe_customer_id": "cus_SECRET", "ai_user_profile": map[string]any{
			"profile_text": "Profile text", "generated_at": at, "data_sources_used": 3, "source_memory_ids": []any{"SECRET-MEMORY-ID"},
		}},
		"users/" + owner + "/people/p1":                   {"id": "p1", "name": "Alice", "created_at": at, "speech_sample_transcripts": []any{"a", "b", "c", "d", "e", "f"}, "speech_samples": []any{"gs://SECRET-AUDIO"}, "speaker_embedding": []any{0.1}},
		"users/" + owner + "/people/p2":                   {"id": "p2", "name": "Dismissed", "created_at": at, "is_dismissed": true},
		"users/" + owner + "/folders/f1":                  {"id": "f1", "name": "Folder", "color": "#fff", "icon": "i", "order": 0, "created_at": at, "updated_at": at, "internal": "SECRET-FOLDER"},
		"users/" + owner + "/screen_activity/a1":          {"timestamp": "2026-01-02 10:00:00.000", "appName": "Window", "windowTitle": "W", "ocrText": "O", "screenshotUrl": "SECRET-SHOT", "embedding": []any{0.1}},
		"users/" + owner + "/screen_activity/a2":          {"timestamp": "2026-01-02 11:00:00.000", "appName": "Window", "windowTitle": "W2", "ocrText": "O2"},
		"users/" + owner + "/action_items/t1":             {"description": "Task", "completed": false, "created_at": at, "conversation_id": "live", "internal_score": "SECRET-TASK"},
		"users/" + owner + "/action_items/t2":             {"description": "Locked task", "completed": false, "created_at": at, "is_locked": true},
		"users/" + owner + "/action_items/t3":             {"description": "Deleted task", "completed": false, "created_at": at, "deleted": true},
		"users/" + owner + "/action_items/t4":             {"description": "Hidden task", "completed": false, "created_at": at, "hidden": true},
		"users/" + owner + "/action_items/t5":             maps.Clone(quarantine),
		"users/" + owner + "/action_items/t6":             {"description": "Source gone task", "completed": false, "created_at": at, "conversation_id": "gone"},
		"users/" + owner + "/deleted_conversations/gone":  {"deleted_at": at},
		"users/" + owner + "/daily_summaries/" + summary:  recap(nil),
		"users/" + owner + "/daily_summaries/hidden":      recap(map[string]any{"id": "hidden", "date": "2025-12-31", "hidden": true}),
		"users/" + owner + "/daily_summaries/quarantined": recap(map[string]any{"id": "quarantined", "date": "2025-12-30", "pre_pairing_quarantined": true}),
		"users/" + owner + "/daily_summaries/held":        recap(map[string]any{"id": "held", "date": "2025-12-29", "home_hidden_reason": "pre_account_untrusted_capture"}),
		"users/" + owner + "/daily_summaries/source-gone": recap(map[string]any{"id": "source-gone", "date": "2025-12-28",
			"conversation_refs": []any{map[string]any{"id": "gone", "title": "Deleted conversation"}}}),
	}
	maps.Copy(docs["users/"+owner+"/action_items/t5"], map[string]any{"description": "Quarantined task", "completed": false, "created_at": at})
	for path, fields := range docs {
		if _, err := c.fs.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
}

func decodeAny(t *testing.T, data []byte) any {
	t.Helper()
	var v any
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatalf("not JSON: %.200s", data)
	}
	return v
}

func keysOf(v any) []string {
	m, _ := v.(map[string]any)
	return slices.Sorted(maps.Keys(m))
}

func idsOf(rows any) string {
	var ids []string
	list, _ := rows.([]any)
	for _, row := range list {
		ids = append(ids, keysOrID(row))
	}
	return strings.Join(ids, ",")
}

func keysOrID(row any) string {
	m, _ := row.(map[string]any)
	id, _ := m["id"].(string)
	return id
}

// Fields and rows Python's response models and filters leave out stay out in Go.
func TestDevReadResponseFields(t *testing.T) {
	c := openDevReads(t)
	body := func(path string) (any, string) {
		w := c.expect(t, path, 200)
		return decodeAny(t, w.Body.Bytes()), w.Body.String()
	}
	// Recaps are checked in developer_access_recaps_test.go.
	for _, path := range []string{"/v1/dev/key", "/v1/dev/user/action-items", "/v1/dev/user/folders", "/v1/dev/user/people", "/v1/dev/user/profile",
		"/v1/dev/user/screen-activity", "/v1/dev/user/screen-activity?limit=1000", "/v1/dev/user/action-items?limit=5000&offset=-4"} {
		_, raw := body(path)
		for _, secret := range []string{"SECRET", c.hash, "hashed_key", "cus_", "owner@example", "user_id", "is_locked", "embedding", "gs://"} {
			if strings.Contains(raw, secret) {
				t.Errorf("%s returns %q: %.400s", path, secret, raw)
			}
		}
	}
	if got, _ := body("/v1/dev/key"); !slices.Equal(keysOf(got), []string{"created_at", "id", "key_prefix", "last_used_at", "name", "scopes"}) {
		t.Errorf("key fields %v", keysOf(got))
	}
	if got, _ := body("/v1/dev/user/profile"); !slices.Equal(keysOf(got), []string{"data_sources_used", "generated_at", "profile_text"}) {
		t.Errorf("profile fields %v", keysOf(got))
	}
	people, _ := body("/v1/dev/user/people")
	list, _ := people.(map[string]any)["people"].([]any)
	if len(list) != 1 || !slices.Equal(keysOf(list[0]), []string{"created_at", "id", "name", "speech_sample_transcripts"}) ||
		len(list[0].(map[string]any)["speech_sample_transcripts"].([]any)) != 5 {
		t.Errorf("people %v", people)
	}
	screen, _ := body("/v1/dev/user/screen-activity?limit=1")
	rows, _ := screen.(map[string]any)["screen_activity"].([]any)
	if len(rows) != 1 || !slices.Equal(keysOf(rows[0]), []string{"app_name", "id", "ocr_text", "timestamp", "window_title"}) {
		t.Errorf("screen %v", screen)
	}
	if tasks, _ := body("/v1/dev/user/action-items"); idsOf(tasks) != "t1" {
		t.Errorf("tasks %s, want only t1 (locked, deleted, hidden, quarantined, source-deleted left out)", idsOf(tasks))
	}
	folders, _ := body("/v1/dev/user/folders")
	if idsOf(folders) != "f1" || slices.Contains(keysOf(folders.([]any)[0]), "internal") {
		t.Errorf("folders %v", folders)
	}
	// Without a memory grant, memory-derived fields are withheld (developer_item_reads.py:21-41).
	for _, path := range []string{"/v1/dev/user/daily-summaries", "/v1/dev/user/daily-summaries/s1"} {
		if _, raw := body(path); strings.Contains(raw, "Learned") || strings.Contains(raw, "stored_memories_created") {
			t.Errorf("summary memories without grant: %.300s", raw)
		}
	}
}

// Every id a client sends is resolved inside the key owner's own tree.
func TestDevReadForeignIdentifiers(t *testing.T) {
	c := openDevReads(t)
	foreign := "foreign-" + c.keyID
	c.seedDevReads(t, foreign, "theirs")
	for _, path := range []string{
		"/v1/dev/user/daily-summaries/theirs",
		"/v1/dev/user/daily-summaries/..%2F..%2F" + foreign + "%2Fdaily_summaries%2Ftheirs",
		"/v1/dev/user/daily-summaries/%2E%2E",
	} {
		// net/http cleans a decoded dot segment with a redirect to a path no route serves.
		w, _ := c.do(t, path, "Bearer "+c.token)
		if (w.Code != 404 && w.Code != 307) || strings.Contains(w.Body.String(), "Recap") {
			t.Errorf("%s: %d %.200s", path, w.Code, w.Body.String())
		}
	}
	// A conversation filter naming another owner's conversation matches nothing of theirs.
	if raw := c.expect(t, "/v1/dev/user/action-items?conversation_id=live", 200).Body.String(); idsOf(decodeAny(t, []byte(raw))) != "t1" {
		t.Errorf("conversation filter %s", raw)
	}
	// A screen cursor minted for another owner, for other filters, or forged, is refused.
	page := c.expect(t, "/v1/dev/user/screen-activity?limit=1", 200)
	var first struct {
		Next string `json:"next_cursor"`
	}
	if err := json.Unmarshal(page.Body.Bytes(), &first); err != nil || first.Next == "" {
		t.Fatalf("no cursor: %s", page.Body.String())
	}
	payload, err := base64.RawURLEncoding.DecodeString(first.Next)
	if err != nil {
		t.Fatal(err)
	}
	theirs := base64.RawURLEncoding.EncodeToString([]byte(strings.Replace(string(payload), `"u":"`+c.owner+`"`, `"u":"`+foreign+`"`, 1)))
	for _, cursor := range []string{theirs, first.Next + "&app=Window", "e30", strings.Repeat("A", 5000)} {
		w := c.expect(t, "/v1/dev/user/screen-activity?limit=1&cursor="+cursor, 400)
		if detail(t, w) != "Invalid cursor" {
			t.Errorf("cursor %.40s: %s", cursor, w.Body.String())
		}
	}
	if next := c.expect(t, "/v1/dev/user/screen-activity?limit=1&cursor="+first.Next, 200).Body.String(); !strings.Contains(next, "W2") {
		t.Errorf("own cursor %s", next)
	}
	// Paging bounds are Python's (Query(ge, le) and clamp_list_page).
	for path, status := range map[string]int{
		"/v1/dev/user/daily-summaries?limit=101": 422, "/v1/dev/user/daily-summaries?offset=-1": 422,
		"/v1/dev/user/daily-summaries?start_date=2026-1-1": 422, "/v1/dev/user/screen-activity?limit=1001": 422,
		"/v1/dev/user/screen-activity?limit=0": 422, "/v1/dev/user/screen-activity?start_date=bad": 400,
		"/v1/dev/user/people?x=1": 400, "/v1/dev/user/profile?uid=" + foreign: 400,
	} {
		c.expect(t, path, status)
	}
}

// Request logs and metrics name the route pattern and a salted tenant hash, never the key,
// owner, ids from the path or any returned text; refusals echo none of them either.
func TestDevReadLogsAndMetrics(t *testing.T) {
	var logs strings.Builder
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&logs, &slog.HandlerOptions{Level: slog.LevelDebug})))
	t.Cleanup(func() { slog.SetDefault(previous) })
	c := openDevReads(t)
	var bodies strings.Builder
	for _, route := range devReads {
		c.expect(t, route.path, 200)
		w, _ := c.do(t, route.path, "Bearer omi_dev_"+hexKey("nope"))
		bodies.WriteString(w.Body.String())
		w, _ = c.do(t, route.path, "Bearer omi_dev_"+strings.Repeat("z", 32))
		bodies.WriteString(w.Body.String())
	}
	c.redisDo(t, "SET", c.rateKey("/v1/dev/user/people", "conversations_read"), "60", "EX", "60")
	w, _ := c.do(t, "/v1/dev/user/people", "Bearer "+c.token)
	bodies.WriteString(w.Body.String())
	families, err := c.batch.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var labels strings.Builder
	for _, family := range families {
		for _, metric := range family.GetMetric() {
			for _, label := range metric.GetLabel() {
				labels.WriteString(label.GetName() + "=" + label.GetValue() + "\n")
			}
		}
	}
	if !strings.Contains(logs.String(), "/v1/dev/user/daily-summaries/{summary_id}") {
		t.Fatalf("no request lines captured: %.300s", logs.String())
	}
	secrets := []string{c.token, strings.TrimPrefix(c.token, "omi_dev_"), c.hash, c.token[:12], c.owner, c.keyID, "Profile text", "Alice", "Recap", hexKey("nope")}
	// Audit lines name the key by its record id (developer_audit_test.go) and nothing else of
	// these; request lines not even that.
	var requests strings.Builder
	for line := range strings.Lines(logs.String()) {
		if !strings.Contains(line, `"msg":"developer_api_`) {
			requests.WriteString(line)
		}
	}
	for _, secret := range secrets[:5] {
		if i := strings.Index(logs.String(), secret); i >= 0 {
			t.Errorf("audit lines contain %q: %.300s", secret, logs.String()[max(0, strings.LastIndex(logs.String()[:i], "\n")):])
		}
	}
	for name, text := range map[string]string{"request logs": requests.String(), "metric labels": labels.String(), "refusals": bodies.String()} {
		for _, secret := range secrets {
			if strings.Contains(text, secret) {
				t.Errorf("%s contain %q", name, secret)
			}
		}
	}
}
