package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpoauthstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type recapCaller struct {
	apix.Call
	context.Context
	id mcpoauthstore.Identity
}

func (c recapCaller) Err() error     { return c.Context.Err() }
func (c recapCaller) Tenant() string { return c.id.UID }
func (c recapCaller) Principal() apix.Principal {
	return apix.Principal{Tenant: c.id.UID, RateKey: mcpRateKey(c.id), Scopes: c.id.Scopes}
}

func TestMCPRPCTailAccess(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	f.write("users/"+f.uid, rpcDoc{"ai_user_profile": rpcDoc{"profile_text": "profile projection", "generated_at": now, "data_sources_used": 3, "source_memory_ids": []string{"mem_a", "mem_b"}, "notes": "private"}})
	f.write(root+"people/a", rpcDoc{"name": "Owner contact", "speech_sample_transcripts": []string{"hello", "two", "three", "four", "five", "private"}, "embedding": "private"})
	f.write(root+"people/b", rpcDoc{"name": "private", "is_dismissed": true})
	f.write("users/foreign/people/a", rpcDoc{"name": "private"})
	f.write(root+"goals/a", rpcDoc{"title": "Read books", "is_active": true, "created_at": now})
	f.write(root+"goals/b", rpcDoc{"title": "Old goal", "is_active": false, "status": "abandoned"})
	f.write(root+"goals/c", rpcDoc{"title": "private", "is_active": true, "hidden": true})
	for i, text := range []string{"the moon", "blue moon", "private moon"} {
		id := fmt.Sprint(i)
		f.write(root+"x_posts/"+id, rpcDoc{"text": text, "kind": "post", "created_at": now.Add(-time.Duration(i) * time.Hour), "hidden": i == 2, "internal": "private"})
		f.write(root+"action_items/"+id, rpcDoc{"id": id, "description": text, "created_at": now.Add(-time.Duration(i) * time.Hour), "completed": i == 1, "deleted": i == 2})
	}
	checkMCPView(t, f.call(f.key, "get_people", "{}"), []string{"Owner contact", "hello"}, []string{"private", "embedding"})
	checkMCPView(t, f.call(f.key, "get_goals", "{}"), []string{"Read books"}, []string{"private", "Old goal"})
	checkMCPView(t, f.call(f.key, "get_goals", `{"include_inactive":true}`), []string{"Old goal"}, []string{"private"})
	const search = `{"query":"BLUE moon","limit":1}`
	checkMCPView(t, f.call(f.key, "search_action_items", search), []string{"blue moon"}, []string{"private", "the moon"})
	for _, name := range []string{"get_user_profile", "get_x_posts", "search_x_posts"} {
		checkMCPView(t, f.call(f.key, name, "{}"), []string{"authorization_denied"}, []string{"moon", "profile projection", "mem_a"})
	}
	f.grant("app", "key")
	checkMCPView(t, f.call(f.key, "get_user_profile", "{}"), []string{"profile projection", `"source_memory_ids":["mem_a","mem_b"]`}, []string{"private"})
	f.write("users/"+f.uid, rpcDoc{"ai_user_profile": rpcDoc{"profile_text": "legacy"}})
	checkMCPView(t, f.call(f.key, "get_user_profile", "{}"), []string{"legacy", `"source_memory_ids":[]`}, nil)
	checkMCPView(t, f.call(f.key, "get_x_posts", `{"kind":"post"}`), []string{"the moon", "blue moon"}, []string{"private"})
	checkMCPView(t, f.call(f.key, "search_x_posts", search), []string{"blue moon", `"relevance_score":1`}, []string{"private", "the moon"})
	f.grant("app", "other")
	checkMCPView(t, f.call(f.key, "get_x_posts", "{}"), []string{"authorization_denied"}, []string{"moon"})
}

// An owner whose newest open rows are mostly deleted makes one search read the whole open
// bucket, then the scan for old rows, then the completed rows: 2,932 documents here.
func TestMCPTaskSearchReadsThreeThousandRows(t *testing.T) {
	f := newRPC(t)
	now := time.Now().UTC()
	f.writeMany(3000, func(i int) (string, rpcDoc) {
		open := i < 2800
		return fmt.Sprintf("users/%s/action_items/%04d", f.uid, i), rpcDoc{
			"description": fmt.Sprintf("row %04d", i), "created_at": now.Add(-time.Duration(i+1) * time.Minute),
			"completed": !open, "deleted": open && i > 0,
		}
	})
	out := f.call(f.key, "search_action_items", `{"query":"0000 2800"}`)
	checkMCPView(t, out, []string{"row 0000", "row 2800"}, []string{"row 0001", "read budget", "isError"})
}

// recaps asks the Go recap page itself. No route leads there until it knows Python's rule for deleted sources.
func (f *rpcFixture) recaps(args string) string {
	f.t.Helper()
	product, err := f.b.mcpProduct()
	if err != nil {
		f.t.Fatal(err)
	}
	op := mcpoauth.Operation{Name: "get_daily_summaries", RPC: true}
	if err = json.Unmarshal([]byte(args), &op.Arguments); err != nil {
		f.t.Fatal(err)
	}
	id := mcpoauthstore.Identity{UID: f.uid, App: "app", Key: "key", Scopes: []string{"conversations.read", "memories.read"}}
	ctx := context.WithValue(f.t.Context(), mcpScopeKey{}, &mcpAdmission{identity: id})
	page, err := product.Execute(ctx, recapCaller{Context: ctx, id: id}, op)
	if err != nil {
		f.t.Fatal(err)
	}
	out, err := json.Marshal(rpcDoc{"result": rpcDoc{"structuredContent": page.Body}})
	if err != nil {
		f.t.Fatal(err)
	}
	return string(out)
}

func TestMCPRPCRecapGrant(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	day := time.Date(2026, 7, 3, 0, 0, 0, 0, time.UTC)
	f.write(root+"daily_summaries/r", rpcDoc{"id": "r", "date": "2026-07-03", "headline": "visible recap", "created_at": day, "memories_learned": []rpcDoc{{"memory_id": "m", "content": "memory content", "internal": "private"}}, "stats": rpcDoc{"memories_created": int64(7)}, "private": "private"})
	f.write(root+"daily_summaries/hidden", rpcDoc{"date": "2026-07-02", "headline": "private", "pre_pairing_quarantined": true})
	f.write(root+"daily_summary_generation/2026-07-02", rpcDoc{"status": "failed"})
	for i := range 3 {
		f.write(root+"conversations/"+fmt.Sprint(i), rpcDoc{"started_at": day, "discarded": false, "recording": i == 1, "pre_pairing_quarantined": i == 2})
	}
	const args = `{"start_date":"2026-07-01","end_date":"2026-07-03"}`
	for _, key := range []string{f.key, f.oauth} {
		checkMCPView(t, f.call(key, "get_daily_summaries", args), []string{"Unknown tool"}, []string{"visible recap", "2026-07"})
	}
	out := f.recaps(args)
	checkMCPView(t, out, []string{"visible recap", "no_recordings", "failed", `"total_conversations":1`}, []string{"private", "memories_", "memory content"})
	f.grant("app", "key")
	checkMCPView(t, f.recaps(args), []string{"memory content", `"memories_learned_count":1`}, []string{"private"})
	f.grant("app", "unrelated")
	checkMCPView(t, f.recaps("{}"), []string{"visible recap"}, []string{"memory content", "memories_", "private"})
}

func TestMCPRPCActivity(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/screen_activity/"
	for i, tm := range []string{"00:00", "01:10", "06:11", "06:30"} {
		f.write(root+fmt.Sprint(i), rpcDoc{"timestamp": "2026-07-03 10:" + tm + ".000", "appName": "Browser", "windowTitle": "work", "ocrText": "ocr " + tm, "clientDeviceId": "desktop", "hidden": i == 3})
	}
	out := f.call(f.key, "get_screen_activity", `{"group_by":"app","cursor":"ignored"}`)
	checkMCPView(t, out, []string{"whole_window", "cursor ignored", `"estimated_observation_seconds":70`, `"count":3`, "desktop", "unknown"}, []string{"ocr", "isError"})
	checkMCPView(t, f.call(f.key, "get_screen_activity", `{"summary":true}`), []string{`"total_screenshots":3`, "synced_screen_activity"}, []string{"ocr"})
	out = f.call(f.key, "get_screen_activity", `{"start_date":"2026-07-03","timezone":"America/New_York","limit":1}`)
	checkMCPView(t, out, []string{"ocr 00:00", "06:00:00-04:00", "next_cursor"}, []string{"desktop", "ocr 06:30"})
	checkMCPView(t, f.call(f.key, "get_screen_activity", fmt.Sprintf(`{"cursor":%q}`, rpcCursor(t, out))), []string{"invalid_arguments"}, []string{"ocr"})
}

func cursorInputs(f *rpcFixture) {
	f.grant("app", "key")
	root := "users/" + f.uid + "/"
	for i, id := range []string{"c", "d"} {
		now := time.Date(2026, 7, 3, 12-i, 0, 0, 123000000, time.UTC)
		f.write(root+"conversations/"+id, mcpSpeechFixture(id, now))
		f.write(root+"messages/"+id, rpcDoc{"id": id, "sender": "human", "plugin_id": nil, "text": "chat " + id, "created_at": now})
		f.write(root+"deleted_conversations/deleted-"+id, rpcDoc{"deleted_at": now, "transcript": "private"})
		f.write(root+"action_items/"+id, rpcDoc{"id": id, "created_at": now, "updated_at": now, "completed": false, "description": "task " + id})
		f.write(root+"screen_activity/"+id, rpcDoc{"timestamp": now.Format(screenClock), "appName": "Ž<🌍&", "ocrText": "screen " + id})
		f.write(root+"memories/"+id, rpcDoc{"created_at": now, "content": "memory " + id})
	}
}

func TestMCPRPCPythonCursors(t *testing.T) {
	python := os.Getenv("MCP_CURSOR_PYTHON")
	if python == "" {
		t.Skip("set MCP_CURSOR_PYTHON to the backend virtualenv interpreter for differential coverage")
	}
	f := newRPC(t)
	cursorInputs(f)
	cases := []struct{ kind, tool, args, want string }{
		{"get_conversations", "get_conversations", `"limit":1`, "Local d"},
		{"get_screen_activity", "get_screen_activity", `"limit":1,"app":"Ž<🌍&"`, "screen c"},
		{"get_daily_summaries", "get_daily_summaries", `"start_date":"2026-07-01","end_date":"2026-07-03","limit":1`, "2026-07-02"},
		{"get_deleted_conversations", "get_deleted_conversations", `"limit":1,"deleted_since":"2024-09-23T01:23:45.123-04:00"`, "deleted-c"},
		{"get_action_items", "get_action_items", `"limit":1,"updated_since":"2024-09-23T01:23:45.123-04:00"`, "task c"},
		{"get_chat_messages", "get_chat_messages", `"limit":1`, "chat d"},
		{"get_memories", "get_memories", `"limit":1,"sort":"updated_desc"`, "memory d"},
		{"window", "get_memories", `"limit":1`, "memory d"},
		{"get_conversation_by_id", "get_conversation_by_id", `"conversation_id":"c","format":"segments","max_chars":4`, "en c"},
		{"ingest_utc", "get_conversations", `"limit":1,"ingested_since":"2025-01-01T00:00:00+00:00"`, "Local c"},
		{"ingest", "get_conversations", `"limit":1,"ingested_since":"2025-01-01T00:00:00Z"`, "Local c"},
		{"search_transcripts", "search_transcripts", `"query":"spoken","limit":1`, "Local d"},
	}
	call := func(tool, args string) string {
		if tool == "get_daily_summaries" {
			return f.recaps(args)
		}
		return f.call(f.key, tool, args)
	}
	tokens := map[string]string{}
	for _, tc := range cases {
		t.Log("Go issues", tc.kind)
		tokens[tc.kind] = rpcCursor(t, call(tc.tool, "{"+tc.args+"}"))
	}
	request, err := json.Marshal(rpcDoc{"uid": f.uid, "tokens": tokens})
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(t.Context(), python, "-B", "testdata/mcp_cursors.py")
	cmd.Stdin = bytes.NewReader(request)
	raw, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("Python cursor validation: %v\n%s", err, raw)
	}
	if err = json.Unmarshal(raw, &tokens); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Log("Go resumes", tc.kind)
		out := call(tc.tool, fmt.Sprintf(`{%s,"cursor":%q}`, tc.args, tokens[tc.kind]))
		checkMCPView(t, out, []string{tc.want}, []string{"isError", "private"})
	}
}

func TestMCPRPCDeletionAndScope(t *testing.T) {
	f := newRPC(t)
	cursorInputs(f)
	out := f.call(f.key, "get_deleted_conversations", `{"limit":1}`)
	checkMCPView(t, out, []string{"deleted-d", `"has_more":true`}, []string{"private", "deleted-c"})
	next := f.call(f.key, "get_deleted_conversations", fmt.Sprintf(`{"cursor":%q}`, rpcCursor(t, out)))
	checkMCPView(t, next, []string{"deleted-c", `"has_more":false`}, []string{"deleted-d", "private"})
	for name := range strings.FieldsSeq("create_memory create_memories edit_memory delete_memory create_action_item complete_action_item update_action_item delete_action_item rename_person dismiss_person process_recent_conversations") {
		checkMCPView(t, f.call(f.key, name, "{}"), []string{"Unknown tool"}, nil)
	}
}

func TestMCPRecapWindow(t *testing.T) {
	date := time.Date(2026, 7, 2, 0, 0, 0, 0, time.UTC)
	for _, days := range [][]string{nil, {"2026-07-02"}} {
		scan := recapScan(mcpoauth.ReadQuery{}, days, false)
		if scan.Orders[0].Descending != scan.DocumentIDDescending {
			t.Fatal("recap scan requires a non-default index")
		}
	}
	for _, start := range []any{date, "2026-07-02T00:00:00+00:00", "2026-07-02T00:00:00.123456Z"} {
		later := map[string]mcpRow{"2026-07-03": {"window_start": start}}
		got := missingRecap(date, date.AddDate(0, 0, 10), "", 1, later)
		if got["status"] != "covered_by_later_recap" || got["covered_by_date"] != "2026-07-03" {
			t.Fatalf("start=%v: %v", start, got)
		}
	}
}
