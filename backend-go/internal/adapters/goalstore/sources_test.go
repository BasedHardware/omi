package goalstore

import (
	"context"
	"errors"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func seedSources(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	rows := map[string]map[string]any{
		"goals/g":                          {"title": "G"},
		"deleted_conversations/deleted":    {"conversation_id": "deleted"},
		"deleted_conversations/kept":       {"kept_by_merge": true},
		"deleted_conversations/redirected": {"sync_merged_into": "live"},
		"conversations/live":               {"title": "x"},
		"conversations/second":             {"title": "x"},
		"conversations/flagged":            {"deleted": true},
		"conversations/merged":             {"deleted": true, "sync_merged_into": "live"},
		"conversations/quarantined":        {"pre_pairing_quarantined": true},
		"conversations/early":              {"home_hidden_reason": "pre_account_untrusted_capture"},
		"conversations/locked":             {"is_locked": true},
		"conversations/withdrawn":          {"v3_owner_deleted": time.Unix(1, 0)},
		"conversations/hidden":             {"hidden": true},
		"conversations/untrusted":          {"capture_time_trust": "untrusted", "started_at": time.Unix(1, 0)},
		"conversations/erased-audio":       {"recording": true, "v3_audio_erased": true},
		"conversations/card":               {"v3_recording_ids": []any{"erased-audio"}},
		"conversations/claimed":            {"claims": []any{map[string]any{"conversation_id": "deleted"}}},
	}
	documents := map[string]map[string]any{}
	for path, row := range rows {
		documents["users/owner/"+path] = row
	}
	b.SetAll(t, documents)
}

func cite(ids ...string) []any {
	refs := []any{map[string]any{"kind": "external", "id": "deleted", "scope": "canonical"}}
	for _, id := range ids {
		refs = append(refs, map[string]any{"kind": "conversation", "id": id, "scope": "canonical"})
	}
	return refs
}

func TestLinkedTasksFollowTheirSourceConversations(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seedSources(t, b)
	long := strings.Repeat("é", 71)
	now := time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC)
	documents, want := map[string]map[string]any{}, []string{}
	add := func(id string, visible bool, row map[string]any) {
		task := map[string]any{"description": long, "completed": false, "goal_id": "g", "workstream_id": "w", "created_at": now, "updated_at": now}
		maps.Copy(task, row)
		documents["users/owner/action_items/"+id] = task
		if visible {
			want = append(want, id)
		}
	}
	own := func(id string) map[string]any { return map[string]any{"conversation_id": id} }
	add("unlinked", true, nil)
	for id, visible := range map[string]bool{
		"live": true, "absent": true, "merged": true, "locked": true,
		"deleted": false, "flagged": false, "quarantined": false, "early": false, "withdrawn": false, "a/b": false, "": false,
		"hidden": false, "untrusted": false, "card": false, "claimed": false,
		// Python hides a task still linked to a conversation with any marker. Only its evidence survives a merge.
		"kept": false, "redirected": false,
	} {
		add("own-"+strings.ReplaceAll(id, "/", "-"), visible, own(id))
	}
	for id, visible := range map[string]bool{
		"live": true, "kept": true, "redirected": true, "deleted": false, "quarantined": false, "locked": false, "withdrawn": false,
	} {
		add("cites-"+id, visible, map[string]any{"provenance": cite(id)})
	}
	add("cites-deleted-and-live", true, map[string]any{"provenance": cite("deleted", "live")})
	add("cites-quarantined-and-live", false, map[string]any{"provenance": cite("quarantined", "live")})
	add("own-live-cites-hidden", true, map[string]any{"conversation_id": "live", "provenance": cite("quarantined", "second", "locked", "deleted", "kept")})
	// The first conversation a suggestion cites is the one it quotes.
	add("suggested-from-live", true, map[string]any{"candidate_id": "c", "provenance": cite("live", "quarantined")})
	add("suggested-from-quarantined", false, map[string]any{"candidate_id": "c", "provenance": cite("quarantined", "live")})
	b.SetAll(t, documents)
	slices.Sort(want)

	detail, ok := read(t, s, call, goals.Read{Operation: goals.Detail, ID: "g"}).(goals.Document)
	if !ok {
		t.Fatal("detail shape")
	}
	goalTasks, ok := detail["tasks"].([]goals.Document)
	if !ok {
		t.Fatal("task shape")
	}
	var streamTasks []goals.Document
	if err := b.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) (err error) {
		streamTasks, err = WorkstreamTasks(tx, "w")
		return err
	}); err != nil {
		t.Fatal(err)
	}
	for route, tasks := range map[string][]goals.Document{"goal": goalTasks, "workstream": streamTasks} {
		got := make([]string, 0, len(tasks))
		for _, task := range tasks {
			id := text(task["id"])
			got = append(got, id)
			wantText := long
			if id == "own-locked" {
				wantText = strings.Repeat("é", 70) + "..."
			}
			if task["description"] != wantText || task["is_locked"] != (id == "own-locked") {
				t.Errorf("%s %s: locked=%v %q", route, id, task["is_locked"], task["description"])
			}
			if cited := citedIDs(task["provenance"]); id == "own-live-cites-hidden" && !slices.Equal(cited, []string{"deleted", "second", "kept"}) {
				t.Errorf("%s keeps evidence %v", route, cited)
			}
		}
		slices.Sort(got)
		if !slices.Equal(got, want) {
			t.Errorf("%s tasks = %v, want %v", route, got, want)
		}
	}
}

func citedIDs(raw any) (ids []string) {
	if refs, ok := raw.([]any); ok {
		for _, ref := range refs {
			if fields, ok := ref.(map[string]any); ok {
				ids = append(ids, text(fields["id"]))
			}
		}
	}
	if refs, ok := raw.([]goals.Document); ok {
		for _, ref := range refs {
			ids = append(ids, text(ref["id"]))
		}
	}
	return ids
}

func TestProgressEventsFollowTheirSourceConversations(t *testing.T) {
	t.Parallel()
	b, s, call := fixture(t)
	seedSources(t, b)
	documents, want := map[string]map[string]any{}, []string{}
	add := func(id string, visible bool, conversations ...string) {
		sequence := 100 - len(documents)
		documents["users/owner/goals/g/events/"+id] = map[string]any{"event_id": id, "goal_id": "g", "sequence": sequence, "kind": "evidence",
			"summary": "Summary " + id, "evidence_refs": cite(conversations...), "created_at": time.Unix(1, 0)}
		if visible {
			want = append(want, id)
		}
	}
	add("unlinked", true)
	for _, id := range []string{"live", "absent", "merged", "kept", "redirected"} {
		add(id, true, id)
	}
	for _, id := range []string{"deleted", "flagged", "quarantined", "early", "locked", "withdrawn", "hidden", "untrusted", "card", "claimed"} {
		add(id, false, id)
	}
	add("deleted-and-live", true, "deleted", "live")
	add("live-and-locked", false, "live", "locked")
	add("live-and-withdrawn", false, "live", "withdrawn")
	b.SetAll(t, documents)
	detail, ok := read(t, s, call, goals.Read{Operation: goals.Detail, ID: "g"}).(goals.Document)
	if !ok {
		t.Fatal("detail shape")
	}
	for route, raw := range map[string]any{
		"detail": detail["progress_events"], "events": read(t, s, call, goals.Read{Operation: goals.Events, ID: "g", Limit: 100}),
	} {
		rows, ok := raw.([]goals.Document)
		if !ok || rows == nil {
			t.Fatal(route, "shape")
		}
		var got []string
		for _, row := range rows {
			got = append(got, text(row["event_id"]))
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s = %v, want %v", route, got, want)
		}
	}
}

func TestGoalReadsFailWhenASourceCannotBeRead(t *testing.T) {
	for _, path := range []string{"/deleted_conversations/live", "/conversations/live"} {
		t.Run(path, func(t *testing.T) {
			b, _, call := fixture(t)
			seedSources(t, b)
			seed(t, b, "/goals/g/events/e", goals.Document{"event_id": "e", "goal_id": "g", "sequence": 1, "kind": "evidence",
				"summary": "Summary", "evidence_refs": cite("live"), "created_at": time.Unix(1, 0)})
			seed(t, b, "/action_items/t", goals.Document{"description": "Task", "completed": false, "goal_id": "g", "conversation_id": "live"})
			s := New(b.Refusing(t, codes.PermissionDenied, path), clock.Fixed{T: time.Unix(1, 0)}, nil, nil)
			for _, operation := range []goals.Query{goals.Detail, goals.Events} {
				_, err := s.Read(t.Context(), call, goals.Read{Operation: operation, ID: "g", Limit: 10})
				var refusal *apix.Error
				if !errors.As(err, &refusal) || refusal.Status != 503 {
					t.Errorf("%s: %v", operation, err)
				}
			}
		})
	}
}

func TestGoalDetailReadsASharedSourceOnce(t *testing.T) {
	b, _, call := fixture(t)
	seedSources(t, b)
	seed(t, b, "/goals/g/events/e", goals.Document{"event_id": "e", "goal_id": "g", "sequence": 1, "kind": "evidence",
		"summary": "Summary", "evidence_refs": cite("live"), "created_at": time.Unix(1, 0)})
	seed(t, b, "/action_items/t", goals.Document{"description": "Task", "completed": false, "goal_id": "g", "conversation_id": "live",
		"created_at": time.Unix(1, 0), "updated_at": time.Unix(1, 0)})
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	reads := map[string]int{}
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(collection, _, _ string, n int) { reads[collection] += n },
		Write:   func(string, string, string) { t.Error("unexpected write") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	detail, ok := read(t, New(store, clock.Fixed{T: time.Unix(1, 0)}, nil, nil), call, goals.Read{Operation: goals.Detail, ID: "g"}).(goals.Document)
	if !ok {
		t.Fatal("detail shape")
	}
	tasks, okTasks := detail["tasks"].([]goals.Document)
	events, okEvents := detail["progress_events"].([]goals.Document)
	if !okTasks || !okEvents || len(tasks) != 1 || len(events) != 1 || reads["users/conversations"] != 1 || reads["users/deleted_conversations"] != 1 {
		t.Errorf("%d tasks and %d events with reads %v", len(tasks), len(events), reads)
	}
}
