package stagedtaskstore_test

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
)

// hide seeds one conversation in every state that hides what was made from it, and two live ones.
func (b sourceBench) hide(t *testing.T) {
	t.Helper()
	b.mark(t)
	user := "users/" + sourceOwner + "/"
	b.raw.SetAll(t, map[string]map[string]any{
		user + "deleted_conversations/kept": {"kept_by_merge": true},
		user + "deleted_conversations/hold": {"legal_hold_deferred": true},
		user + "conversations/live":         {"title": "x"},
		user + "conversations/second":       {"title": "x"},
		user + "conversations/quarantined":  {"pre_pairing_quarantined": true},
		user + "conversations/early":        {"home_hidden_reason": "pre_account_untrusted_capture"},
		user + "conversations/locked":       {"is_locked": true},
		user + "conversations/withdrawn":    {"v3_audio_erased": true},
		user + "conversations/flagged":      {"deleted": true},
		user + "conversations/redirect":     {"deleted": true, "sync_merged_into": "live"},
		user + "conversations/redirect-q":   {"deleted": true, "sync_merged_into": "quarantined"},
	})
}

func (b sourceBench) items(t *testing.T) map[string]string {
	t.Helper()
	var page struct {
		Items []struct {
			ID          string `json:"id"`
			Description string `json:"description"`
		} `json:"items"`
	}
	if err := json.Unmarshal([]byte(b.ask(t, "/v1/staged-tasks", http.StatusOK)), &page); err != nil {
		t.Fatal(err)
	}
	items := map[string]string{}
	for _, item := range page.Items {
		items[item.ID] = item.Description
	}
	return items
}

// ask is get for a test that does not count the marker reads.
func (b sourceBench) ask(t *testing.T, target string, want int) string {
	t.Helper()
	response := send(t, b.http, target)
	if response.Code != want {
		t.Errorf("GET %s = %d, want %d: %s", target, response.Code, want, response.Body)
	}
	return response.Body.String()
}

func TestCandidateVisibilityFollowsItsConversations(t *testing.T) {
	b := openSources(t)
	b.hide(t)
	screen := map[string]any{"kind": "local_screen", "id": "screen-1", "scope": "device_local", "device_id": "macos_1"}
	for age, tc := range []struct {
		id             string
		cites          []string
		screen         bool
		staged, record bool // Shown by the staged-task list, and by the routes that answer the whole Candidate.
	}{
		{"from-live", []string{"live"}, false, true, true},
		{"from-merged", []string{"merged"}, false, true, true},
		{"from-kept", []string{"kept"}, false, true, true},
		{"from-redirect", []string{"redirect"}, false, true, true},
		{"from-absent", []string{"absent"}, false, true, true},
		{"from-deleted", []string{"deleted"}, false, false, false},
		{"from-hold", []string{"hold"}, false, false, false},
		{"from-flagged", []string{"flagged"}, false, false, false},
		{"from-quarantined", []string{"quarantined"}, false, false, false},
		{"from-early", []string{"early"}, false, false, false},
		{"from-redirect-q", []string{"redirect-q"}, false, false, false},
		{"from-locked", []string{"locked"}, false, false, false},
		{"from-withdrawn", []string{"withdrawn"}, false, false, false},
		{"deleted-then-live", []string{"deleted", "live"}, false, true, true},
		{"live-then-deleted", []string{"live", "deleted"}, false, true, true},
		{"deleted-and-screen", []string{"deleted"}, true, true, true},
		{"deleted-then-quarantined", []string{"deleted", "quarantined"}, false, true, false},
		{"deleted-then-locked", []string{"deleted", "locked"}, false, true, false},
		{"deleted-then-withdrawn", []string{"deleted", "withdrawn"}, false, true, false},
		{"deleted-then-hold", []string{"deleted", "hold"}, false, false, false},
		// The staged-task list answers no evidence, so a later source does not hide the task.
		{"live-then-quarantined", []string{"live", "quarantined"}, false, true, false},
		{"live-then-locked", []string{"live", "locked"}, false, true, false},
		{"live-then-withdrawn", []string{"live", "withdrawn"}, false, true, false},
		// The first conversation is the one the task quotes.
		{"quarantined-then-live", []string{"quarantined", "live"}, false, false, false},
		{"locked-then-live", []string{"locked", "live"}, false, false, false},
		{"quarantined-and-screen", []string{"quarantined"}, true, false, false},
	} {
		refs := []any{}
		for _, conversation := range tc.cites {
			refs = append(refs, map[string]any{"kind": "conversation", "id": conversation, "scope": "canonical"})
		}
		if tc.screen {
			refs = append(refs, screen)
		}
		b.candidate(t, tc.id, age, map[string]any{"source_surface": "legacy_staged", "evidence_refs": refs})
		if _, shown := b.items(t)[tc.id]; shown != tc.staged {
			t.Errorf("%s in staged tasks = %v, want %v", tc.id, shown, tc.staged)
		}
		status := http.StatusNotFound
		if tc.record {
			status = http.StatusOK
		}
		b.ask(t, "/v1/candidates/"+tc.id, status)
		if shown := strings.Contains(b.ask(t, "/v1/candidates?status=pending", http.StatusOK), `"`+tc.id+`"`); shown != tc.record {
			t.Errorf("%s in candidates = %v, want %v", tc.id, shown, tc.record)
		}
	}
}

func TestLegacyRowVisibilityFollowsItsConversation(t *testing.T) {
	b := openSources(t)
	b.hide(t)
	long := strings.Repeat("é", 71)
	rows := map[string]map[string]any{}
	want := map[string]string{"live": long, "redirect": long, "absent": long, "locked": strings.Repeat("é", 70) + "..."}
	for _, id := range []string{"live", "redirect", "absent", "locked", "deleted", "merged", "kept", "hold", "flagged", "quarantined", "early", "withdrawn", "redirect-q"} {
		rows["users/"+sourceOwner+"/staged_tasks/"+id] = map[string]any{"description": long, "conversation_id": id, "created_at": b.now}
	}
	want["row-locked"] = want["locked"]
	rows["users/"+sourceOwner+"/staged_tasks/row-locked"] = map[string]any{"description": long, "is_locked": true, "created_at": b.now}
	b.raw.SetAll(t, rows)
	got := b.items(t)
	for id, text := range want {
		if got[id] != text {
			t.Errorf("%s = %q, want %q", id, got[id], text)
		}
	}
	if len(got) != len(want) {
		t.Errorf("staged tasks = %v", got)
	}
	// A Candidate that stands for a hidden row has no other source.
	stands := func(id, row string) {
		b.candidate(t, id, 1, map[string]any{"source_surface": "legacy_staged", "evidence_refs": []any{
			map[string]any{"kind": "external", "id": "legacy-staged-" + row, "scope": "canonical"},
		}})
	}
	stands("for-quarantined", "quarantined")
	stands("for-live", "live")
	b.ask(t, "/v1/candidates/for-quarantined", http.StatusNotFound)
	b.ask(t, "/v1/candidates/for-live", http.StatusOK)
	got = b.items(t)
	if _, shown := got["for-quarantined"]; shown || got["for-live"] == "" || got["live"] != "" {
		t.Errorf("staged tasks = %v", got)
	}
}

func TestStagedReadsFailWhenAConversationCannotBeRead(t *testing.T) {
	b := openSources(t)
	b.hide(t)
	b.candidate(t, "live", 1, map[string]any{"source_surface": "legacy_staged"}, "second")
	b.http = b.serve(t, b.raw.Refusing(t, codes.PermissionDenied, "/conversations/second"))
	for _, target := range []string{"/v1/candidates", "/v1/candidates/live", "/v1/candidates?surface=suggested", "/v1/staged-tasks"} {
		if body := b.ask(t, target, http.StatusServiceUnavailable); strings.Contains(body, "Fixture") {
			t.Errorf("%s answered %s", target, body)
		}
	}
}

func TestStagedReadsAtTheRowLimit(t *testing.T) {
	const limit = 5000
	user := "users/" + sourceOwner + "/"
	for _, collection := range []string{"staged_tasks", "candidates"} {
		t.Run(collection, func(t *testing.T) {
			b := openSources(t)
			rows := map[string]map[string]any{}
			closed := func(i int) map[string]any {
				return map[string]any{"completed": true, "account_generation": 0, "created_at": b.now.Add(time.Duration(i) * time.Second)}
			}
			for i := range limit - 1 {
				rows[fmt.Sprintf("%s%s/row-%04d", user, collection, i)] = closed(i)
			}
			b.raw.SetAll(t, rows)
			open := "zz-open"
			if collection == "candidates" {
				b.candidate(t, open, 60, map[string]any{"source_surface": "legacy_staged"})
			} else {
				b.seed(t, user+"staged_tasks/"+open, map[string]any{"description": "Open", "created_at": b.now})
			}
			// Exactly the limit: the collection ends there, so nothing is missing.
			if got := b.items(t); got[open] == "" || len(got) != 1 {
				t.Errorf("at the limit = %v", got)
			}
			if collection == "candidates" {
				b.list(t, "limit=1&offset=4999", 0, false, open)
			}
			// One row more could hide or reorder an open one, so the read refuses instead of answering a part.
			b.seed(t, user+collection+"/0", closed(limit))
			b.ask(t, "/v1/staged-tasks", http.StatusServiceUnavailable)
			if collection == "candidates" {
				b.ask(t, "/v1/candidates?limit=1&offset=5000", http.StatusServiceUnavailable)
			}
		})
	}
}
