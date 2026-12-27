package main

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func checkMCPView(t *testing.T, out string, want, reject []string) {
	t.Helper()
	for _, token := range want {
		if !strings.Contains(out, token) {
			t.Fatalf("missing %q in %.1600s", token, out)
		}
	}
	for _, token := range reject {
		if strings.Contains(out, token) {
			t.Fatalf("unexpected %q in %.1600s", token, out)
		}
	}
}

func TestMCPRPCMixedHistoricalPaging(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	codec := crypt.New(strings.Repeat("z", 32))
	sealed, err := codec.Seal(f.uid, []byte("early memory"))
	if err != nil {
		t.Fatal(err)
	}
	f.write(root+"memories/early", rpcDoc{"content": sealed, "data_protection_level": "enhanced", "created_at": now})
	f.write(root+"memories/later", rpcDoc{"created_at": now.Add(-time.Hour), "updated_at": now.Add(-time.Minute), "content": "later memory"})
	for _, id := range []string{"locked", "missing", "override", "deleted", "activity", "alias", "review", "duplicate"} {
		row := rpcDoc{"content": "forbidden " + id, "created_at": now.Add(-time.Second)}
		switch id {
		case "locked":
			row["is_locked"] = true
		case "missing":
			f.write(root+"memory_items/"+id, rpcDoc{"status": "deleted"})
		case "override":
			f.write(root+"memory_historical_overrides/"+id, rpcDoc{"hidden": true})
		case "deleted":
			f.write(fmt.Sprintf("%smemory_deletion_receipts/receipt_%x", root, codec.Sign([]byte("memory-privacy-receipt.v2\n"+f.uid+"\n"+id))), rpcDoc{"deleted_at": now})
		case "activity":
			row["category"] = "activity"
		case "alias":
			row["uid"] = "foreign"
		case "review":
			row["user_review"] = false
		case "duplicate":
			f.write(root+"memory_items/"+id, rpcDoc{"memory_id": id, "uid": f.uid, "visibility": "private", "version": 1, "tier": "short_term", "status": "active", "processing_state": "processed", "content": "canonical version", "source_state": "active", "user_asserted": true, "sensitivity_labels": []string{}, "captured_at": now.Add(-time.Hour), "updated_at": now.Add(-time.Minute * 2), "expires_at": now.Add(time.Hour)})
		}
		f.write(root+"memories/"+id, row)
	}
	out := f.call(f.key, "get_memories", "{}")
	checkMCPView(t, out, []string{"early memory", "later memory", "canonical version"}, []string{"forbidden", "isError"})
	first := f.call(f.key, "get_memories", `{"sort":"updated_desc","limit":1}`)
	checkMCPView(t, first, []string{"early memory"}, []string{"later memory", "forbidden"})
	cursor := rpcCursor(t, first)
	f.write(root+"memories/new", rpcDoc{"created_at": now.Add(time.Second), "content": "concurrent insert"})
	next := f.call(f.key, "get_memories", fmt.Sprintf(`{"sort":"updated_desc","limit":1,"cursor":%q}`, cursor))
	checkMCPView(t, next, []string{"later memory"}, []string{"early memory", "forbidden", "concurrent insert"})
	out = f.call(f.key, "get_memories", fmt.Sprintf(`{"sort":"updated_desc","include_activity":true,"cursor":%q}`, cursor))
	checkMCPView(t, out, []string{"invalid_arguments"}, nil)
}

func mcpSpeechFixture(id string, now time.Time) rpcDoc {
	return rpcDoc{"id": id, "status": "completed", "discarded": false, "created_at": now, "arrival_at": now,
		"structured":          rpcDoc{"title": "Local " + id, "sections": []rpcDoc{{"heading": "Choice", "kind": "topic", "source_segment_ids": []string{"s"}}}},
		"transcript_segments": []rpcDoc{{"id": "s", "text": "spoken " + id, "start": 1.0, "end": 4.0, "is_user": true}}}
}

func TestMCPRPCTranscriptViews(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	for _, id := range []string{"c", "gone", "locked"} {
		r := mcpSpeechFixture(id, now)
		r["is_locked"] = id == "locked"
		f.write(root+"conversations/"+id, r)
	}
	f.write(root+"deleted_conversations/gone", rpcDoc{"deleted_at": now})
	out := f.call(f.key, "get_conversations", `{"include_transcript":true,"format":"segments","max_chars":4}`)
	checkMCPView(t, out, []string{"spok", "transcript_next_cursor", "paid_plan_required"}, []string{"spoken locked", "Local gone", "isError"})
	out = f.call(f.oauth, "get_conversations_by_ids", `{"conversation_ids":["c","c","gone","locked","missing"]}`)
	checkMCPView(t, out, []string{"spoken c", "paid_plan_required", `"not_found":["gone","missing"]`}, []string{"spoken locked", "Local gone", "isError"})
	out = f.call(f.key, "get_conversation_by_id", `{"conversation_id":"c","view":"outline"}`)
	checkMCPView(t, out, []string{"Choice", `"first_segment":0`, `"segment_count":1`}, []string{"spoken c", "isError"})
	out = f.call(f.key, "get_conversations", fmt.Sprintf(`{"ingested_since":%q,"limit":1}`, now.Add(-time.Hour).Format(time.RFC3339)))
	checkMCPView(t, out, []string{"Local c", "next_cursor"}, []string{"Local gone"})
	out = f.call(f.key, "get_conversations", fmt.Sprintf(`{"ingested_since":%q,"limit":1,"cursor":%q}`, now.Add(-time.Hour).Format(time.RFC3339), rpcCursor(t, out)))
	checkMCPView(t, out, []string{"next_ingested_since"}, []string{"Local c", "Local gone", "isError"})
}

func TestMCPRPCCorrectedSpeech(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	r := mcpSpeechFixture("c", time.Now().UTC())
	r["has_transcript_corrections"] = true
	f.write(root+"conversations/c", r)
	correction := rpcDoc{"undone": false, "segment_index": 0, "segment_id": "s", "start": 1.0, "kind": "transcript", "before": "spoken c", "after": "corrected result"}
	f.write(root+"transcript_corrections/c", rpcDoc{"source": []rpcDoc{correction}})
	out := f.call(f.key, "get_conversation_by_id", `{"conversation_id":"c","format":"segments","max_chars":6}`)
	checkMCPView(t, out, []string{"correc"}, []string{"spoken c", "isError"})
	cursor := rpcCursor(t, out)
	for _, args := range []string{`{"query":"CORRECTED"}`, `{"query":"CORRECTED","conversation_id":"c"}`} {
		out = f.call(f.key, "search_transcripts", args)
		checkMCPView(t, out, []string{"corrected result", "literal_transcript_scan"}, []string{"spoken c", "isError"})
	}
	correction["after"] = "another correction"
	f.write(root+"transcript_corrections/c", rpcDoc{"source": []rpcDoc{correction}})
	out = f.call(f.key, "get_conversation_by_id", fmt.Sprintf(`{"conversation_id":"c","format":"segments","max_chars":6,"cursor":%q}`, cursor))
	checkMCPView(t, out, []string{"invalid_arguments"}, []string{"another"})
}

func TestMCPRPCConversationSearch(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	for _, id := range []string{"c", "gone", "foreign", "locked"} {
		r := mcpSpeechFixture(id, now)
		r["is_locked"] = id == "locked"
		f.write(root+"conversations/"+id, r)
	}
	f.write(root+"deleted_conversations/gone", rpcDoc{"deleted_at": now})
	out := f.call(f.key, "search_conversations", `{"query":"spoken"}`)
	checkMCPView(t, out, []string{"Local c", "keyword_only", "spoken c"}, []string{"index-secret", "Local gone", "Local foreign", "isError"})
	out = f.call(f.oauth, "search_transcripts", `{"query":"spoken","limit":1}`)
	checkMCPView(t, out, []string{"spoken foreign", "next_cursor"}, []string{"spoken locked", "spoken gone", "isError"})
	out = f.call(f.key, "search_transcripts", fmt.Sprintf(`{"query":"spoken","limit":1,"cursor":%q}`, rpcCursor(t, out)))
	checkMCPView(t, out, []string{"spoken c"}, []string{"spoken foreign", "spoken locked", "spoken gone", "isError"})
	f.write("users/"+f.uid, rpcDoc{"data_protection_level": "e2ee"})
	out = f.call(f.key, "search_conversations", `{"query":"spoken"}`)
	checkMCPView(t, out, []string{"unavailable"}, []string{"spoken c"})
	if f.calls.Load() != 1 {
		t.Fatal("queried index for protected user")
	}
}

func TestMCPRPCChatAndTaskPages(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	for i, id := range []string{"reported", "first", "next"} {
		f.write(root+"messages/"+id, rpcDoc{"id": id, "plugin_id": nil, "sender": "human", "server_input_source": "voice_upload", "reported": id == "reported", "created_at": now.Add(-time.Duration(i) * time.Minute), "text": "text " + id, "attachments": "private"})
	}
	first := f.call(f.key, "get_chat_messages", `{"limit":1}`)
	checkMCPView(t, first, []string{"text first", "voice_upload"}, []string{"text next", "private", "text reported", "isError"})
	next := f.call(f.oauth, "get_chat_messages", fmt.Sprintf(`{"limit":1,"cursor":%q}`, rpcCursor(t, first)))
	checkMCPView(t, next, []string{"text next"}, []string{"text first", "text reported", "next_cursor"})
	f.write(root+"conversations/c", mcpSpeechFixture("c", now))
	for _, id := range []string{"pending", "done"} {
		f.write(root+"action_items/"+id, rpcDoc{"id": id, "completed": id == "done", "description": "task " + id, "created_at": now, "updated_at": now, "conversation_id": "c", "evidence": "private"})
	}
	out := f.call(f.key, "get_action_items", `{"completed":false}`)
	checkMCPView(t, out, []string{"task pending", `"source_started_at":"`}, []string{"task done", "private", "isError"})
	out = f.call(f.oauth, "get_action_items", fmt.Sprintf(`{"updated_since":%q,"limit":1}`, now.Format(time.RFC3339)))
	checkMCPView(t, out, []string{"task done", "next_cursor"}, []string{"task pending", "private", "isError"})
	out = f.call(f.oauth, "get_action_items", fmt.Sprintf(`{"updated_since":%q,"limit":1,"cursor":%q}`, now.Format(time.RFC3339), rpcCursor(t, out)))
	checkMCPView(t, out, []string{"task pending"}, []string{"task done", "next_cursor", "isError"})
}

func TestMCPRPCChatLeavesOutAnswersFromDeletedConversations(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	for i, m := range []struct{ id, sender, source string }{{"a", "ai", "gone"}, {"b", "human", "gone"}, {"c", "ai", "kept"}, {"d", "ai", ""}, {"e", "ai", "moved"}} {
		row := rpcDoc{"id": m.id, "plugin_id": nil, "sender": m.sender, "created_at": now.Add(-time.Duration(i) * 2 * time.Hour), "text": "text " + m.id, "memories_id": []string{}}
		if m.source != "" {
			row["memories_id"] = []string{m.source}
		}
		f.write(root+"messages/"+m.id, row)
	}
	// Nothing was removed since the day before the oldest answer, so an id that is not stored yet takes none away.
	f.write(root+"deleted_conversations/another", rpcDoc{"deleted_at": now.Add(-33 * time.Hour)})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text a", "text b", "text c", "text d", "text e"}, []string{"isError"})
	f.write(root+"deleted_conversations/another", rpcDoc{"deleted_at": now.Add(-31 * time.Hour)})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text b", "text d"}, []string{"text a", "text c", "isError"})
	for _, id := range []string{"kept", "target", "gone"} {
		f.write(root+"conversations/"+id, rpcDoc{"id": id})
	}
	f.write(root+"conversations/moved", rpcDoc{"pre_pairing_quarantined": true})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text a", "text b", "text c", "text d"}, []string{"text e", "isError"})
	f.write(root+"conversations/moved", rpcDoc{"id": "moved"})
	f.write(root+"deleted_conversations/gone", rpcDoc{"deleted_at": now})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text b", "text c", "text d", "text e"}, []string{"text a", "null,", "isError"})
	// A merge only moved the words, until the conversation that holds them is deleted.
	f.write(root+"deleted_conversations/moved", rpcDoc{"deleted_at": now, "sync_merged_into": "target"})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text c", "text e"}, []string{"text a", "isError"})
	f.write(root+"deleted_conversations/target", rpcDoc{"deleted_at": now})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"text c"}, []string{"text a", "text e", "isError"})
	// The answer left out still counts, so the next page starts right after it.
	first := f.call(f.key, "get_chat_messages", `{"limit":1}`)
	checkMCPView(t, first, []string{`"messages":[]`, "next_cursor"}, []string{"text a", "text b", "isError"})
	next := f.call(f.key, "get_chat_messages", fmt.Sprintf(`{"limit":1,"cursor":%q}`, rpcCursor(t, first)))
	checkMCPView(t, next, []string{"text b"}, []string{"text a", "text c", "isError"})
}

func TestAnsweredSinceNeedsEveryDate(t *testing.T) {
	t.Parallel()
	now := time.Now()
	if got := answeredSince([]mcpRow{{"created_at": now}, {"created_at": "yesterday"}}); !got.IsZero() {
		t.Fatalf("an answer without a date: %v", got)
	}
	if got := answeredSince([]mcpRow{{"created_at": now}, {"created_at": now.Add(-time.Hour)}}); !got.Equal(now.Add(-25 * time.Hour)) {
		t.Fatalf("a day before the oldest: %v", got)
	}
}

func TestMCPChatPageWithoutItsDeletionCheck(t *testing.T) {
	docs := docstoretest.Open(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	if _, err := docs.Raw.Doc("users/owner/messages/a").Set(t.Context(), rpcDoc{"id": "a", "plugin_id": nil, "sender": "ai", "created_at": time.Now(), "text": "text a", "memories_id": []string{"c"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := docs.Raw.Doc("users/owner/conversations/c").Set(t.Context(), rpcDoc{"id": "c"}); err != nil {
		t.Fatal(err)
	}
	query := mcpoauth.ReadQuery{Limit: 5}
	reads := &mcpReads{batch: &batch{docs: docs.Store}}
	page, err := reads.chatPage(t.Context(), call, query)
	if rows, ok := page["messages"].([]mcpRow); err != nil || !ok || len(rows) != 1 {
		t.Fatalf("page: %v %v", page, err)
	}
	reads.docs = docs.Refusing(t, codes.PermissionDenied, "deleted_conversations")
	page, err = reads.chatPage(t.Context(), call, query)
	var refused *apix.Error
	if page != nil || !errors.As(err, &refused) || refused.Status != 503 {
		t.Fatalf("a page without its check: %v %v", page, err)
	}
}

func TestMCPRPCAdditionalScopes(t *testing.T) {
	f := newRPC(t)
	secret := strings.TrimPrefix(f.key, "omi_mcp_")
	f.write("mcp_api_keys/key", rpcDoc{"user_id": f.uid, "app_id": "app", "hashed_key": fmt.Sprintf("%x", sha256.Sum256([]byte(secret))), "explicit_scopes": true, "scopes": []string{"memories.read"}})
	for tool, scope := range map[string]string{"get_screen_activity": "screen_activity.read", "get_people": "people.read", "get_goals": "goals.read", "get_daily_summaries": "conversations.read", "search_action_items": "action_items.read", "get_deleted_conversations": "conversations.read", "get_chat_messages": "chat.read", "get_action_items": "action_items.read", "get_conversations_by_ids": "conversations.read", "search_conversations": "conversations.read", "search_transcripts": "conversations.read"} {
		out := f.call(f.key, tool, "{}")
		checkMCPView(t, out, []string{"insufficient_scope", scope}, []string{"invalid_arguments"})
	}
	if f.calls.Load() != 0 {
		t.Fatal("index reached before scope check")
	}
}

func TestMCPRPCProtectedChat(t *testing.T) {
	f := newRPC(t)
	codec := crypt.New(strings.Repeat("z", 32))
	root := "users/" + f.uid + "/messages/e"
	for _, owner := range []string{f.uid, "wrong-owner"} {
		encrypted, err := codec.Seal(owner, []byte("decrypted message"))
		if err != nil {
			t.Fatal(err)
		}
		f.write(root, rpcDoc{"id": "e", "plugin_id": nil, "created_at": time.Now().UTC(), "text": encrypted, "data_protection_level": "enhanced", "sender": "human"})
		out := f.call(f.key, "get_chat_messages", "{}")
		if owner == f.uid {
			checkMCPView(t, out, []string{"decrypted message"}, []string{encrypted, "isError"})
		} else {
			checkMCPView(t, out, []string{"unavailable"}, []string{encrypted, "decrypted message"})
		}
	}
	f.write(root, rpcDoc{"id": "e", "plugin_id": nil, "created_at": time.Now().UTC(), "text": "edited later", "data_protection_level": "enhanced", "sender": "human"})
	checkMCPView(t, f.call(f.key, "get_chat_messages", "{}"), []string{"edited later"}, []string{"unavailable", "isError"})
}

func TestMCPRPCTaskVisibilityAndLegacySync(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/action_items/"
	now := time.Now().UTC().Truncate(time.Second)
	for field, value := range (rpcDoc{"hidden": true, "suppressed": true, "pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"}) {
		f.write(root+"a-"+field, rpcDoc{"description": "private item", "created_at": now, "updated_at": now, "completed": false, field: value})
	}
	f.write(root+"public", rpcDoc{"description": "allowed item", "created_at": now, "updated_at": now, "completed": false})
	f.write(root+"legacy", rpcDoc{"description": "legacy task", "created_at": "2025-01-02T03:04:05Z", "due_at": "2025-02-02T03:04:05Z", "updated_at": now, "status": "completed", "completed": nil})
	out := f.call(f.key, "get_action_items", `{"completed":false,"limit":1}`)
	checkMCPView(t, out, []string{"allowed item"}, []string{"private item", "isError", "next_cursor"})
	first := f.call(f.key, "get_action_items", fmt.Sprintf(`{"updated_since":%q,"limit":4}`, now.Format(time.RFC3339)))
	checkMCPView(t, first, []string{`"action_items":[]`, "next_cursor"}, []string{"private item", "isError"})
	out = f.call(f.key, "get_action_items", fmt.Sprintf(`{"updated_since":%q,"cursor":%q}`, now.Format(time.RFC3339), rpcCursor(t, first)))
	checkMCPView(t, out, []string{"legacy task", `"completed":true`, `"source":"legacy"`, "2025-01-02T03:04:05Z", "2025-02-02T03:04:05Z"}, []string{"private item", "isError", "next_cursor"})
}

func TestMCPRPCDeferredAndMultiwordSearch(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/conversations/c"
	row := mcpSpeechFixture("c", time.Now().UTC())
	row["processing_deferred"] = true
	row["transcript_segments"] = []rpcDoc{{"text": "Ｂudget and review of Straße plan with no label"}, {"text": "separate token"}}
	f.write(root, row)
	for _, args := range []string{`{"query":"review","conversation_id":"c"}`, `{"query":"review"}`} {
		checkMCPView(t, f.call(f.key, "search_transcripts", args), []string{`"matches":[]`}, []string{"Straße", "isError"})
	}
	row["processing_deferred"] = false
	f.write(root, row)
	for _, query := range []string{"budget review", "STRASSE", "review of"} {
		out := f.call(f.key, "search_transcripts", fmt.Sprintf(`{"query":%q,"conversation_id":"c"}`, query))
		checkMCPView(t, out, []string{"Straße"}, []string{"isError"})
	}
	for _, query := range []string{"budget token", "plan B"} {
		out := f.call(f.key, "search_transcripts", fmt.Sprintf(`{"query":%q,"conversation_id":"c"}`, query))
		checkMCPView(t, out, []string{`"matches":[]`}, []string{"Straße", "isError"})
	}
}
