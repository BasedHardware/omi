package apidreplay

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Final state alone cannot distinguish one set/delete from two identical commits.
type storeMeter struct{ writes, deletes atomic.Int64 }

func (m *storeMeter) record(_, op, _ string) {
	if op == "delete" {
		m.deletes.Add(1)
	} else {
		m.writes.Add(1)
	}
}

func (m *storeMeter) compare(c parityCase) error {
	want := c.Then
	w, d := m.writes.Load(), m.deletes.Load()
	if plan, ok := reminderCommits(c.ID); ok {
		// Go writes and consumes candidate_resolution_claims/{id}.pending_reminder.
		// Check both sides independently, even if the raw totals happen to match.
		gw, gd := plan.sharedWrites+1, plan.sharedDeletes+1
		pw, pd := plan.sharedWrites+plan.pythonOnlyWrites, plan.sharedDeletes
		if w != int64(gw) || d != int64(gd) || want.Cost.Writes != pw || want.Cost.Deletes != pd {
			return fmt.Errorf("Firestore writes/deletes: Go %d/%d (want %d/%d), Python %d/%d (want %d/%d)", w, d, gw, gd, want.Cost.Writes, want.Cost.Deletes, pw, pd)
		}
		return nil
	}
	if w != int64(want.Cost.Writes) || d != int64(want.Cost.Deletes) {
		return fmt.Errorf("Firestore writes/deletes: Go %d/%d, Python %d/%d", w, d, want.Cost.Writes, want.Cost.Deletes)
	}
	return nil
}

type reminderPlan struct {
	sharedWrites, sharedDeletes, pythonOnlyWrites int
}

// Pin the traced operations for fresh decisions in TestTaskRemindersPython.
// Retries, refusals, duplicate promotions and new cases retain exact parity.
func reminderCommits(id string) (reminderPlan, bool) {
	const (
		decision = 2            // action_items and candidates
		create   = decision + 2 // pending and terminal candidate_integration_outbox
		promote  = create + 3   // materialize candidate, idempotency alias and pending claim
		dispatch = 3            // Python claims, refreshes the lease and records the provider outcome separately
		edit     = 1            // Python meters the second writer; Go's REST fixture is outside docstore
		receipt  = 1            // Python patches creation_receipt after creating the task
	)
	switch id {
	case "candidate-accept-push-complete", "candidate-accept-push-legacy-bad", "candidate-accept-push-legacy-date",
		"candidate-accept-push-legacy-minute", "candidate-accept-push-legacy-naive", "candidate-accept-push-legacy-offset":
		return reminderPlan{decision, 0, 0}, true
	case "candidate-accept-push-due", "candidate-accept-push-many", "candidate-accept-push-one", "candidate-accept-push-refused":
		return reminderPlan{create, 0, dispatch}, true
	case "candidate-accept-push-stale-token", "staged-promote-push-candidate":
		return reminderPlan{create, 1, dispatch}, true // delete token or staged row
	case "candidate-accept-edits-anchor", "candidate-accept-push-workstream":
		return reminderPlan{create + 2, 0, dispatch}, true // workstream and event
	case "candidate-accept-push-date":
		return reminderPlan{create, 0, receipt + dispatch}, true
	case "candidate-accept-push-reminder-disabled":
		return reminderPlan{create, 0, receipt}, true
	case "candidate-accept-edits-complete", "candidate-accept-edits-edit":
		return reminderPlan{create, 0, edit + dispatch}, true
	case "candidate-accept-edits-delete":
		return reminderPlan{create, 0, edit + 1}, true // only claim before task_not_found
	case "staged-promote-push-locked":
		return reminderPlan{create - 1, 0, dispatch}, true // existing task, no retirement
	case "staged-promote-push-due":
		return reminderPlan{promote, 1, dispatch}, true
	case "staged-promote-edits-complete", "staged-promote-edits-edit":
		return reminderPlan{promote, 1, edit + dispatch}, true
	case "staged-promote-edits-delete":
		return reminderPlan{promote, 1, edit + 1}, true
	default:
		return reminderPlan{}, false
	}
}

// These older ports have different commit shapes even on matching final
// documents. They still compare every changed document and tombstone.
// Limit gaps to the original recording revisions. A new recording cannot
// inherit a relaxed count check just by sharing a unit name.
func legacyCommitShape(c parityCase) bool {
	// Enforce the reminder contract on the original archives as well.
	if strings.HasPrefix(c.ID, "candidate-accept-push-") || strings.HasPrefix(c.ID, "candidate-accept-edits-") ||
		strings.HasPrefix(c.ID, "staged-promote-push-") || strings.HasPrefix(c.ID, "staged-promote-edits-") {
		return false
	}
	switch c.Python.Commit {
	case "056be7f59d44345d572316cf63f4977cee486fc9":
		return strings.HasPrefix(c.ID, "chat-data-save-")
	case "fc3275eafc5208e2964bd2fbdbfd087116021a05":
		return strings.HasPrefix(c.ID, "owner-people-")
	case "baeeea0902d5cafbe78dfbfc53f83738baeae557":
		return strings.HasPrefix(c.ID, "speakers-delete-") || strings.HasPrefix(c.ID, "speakers-sample-") || strings.HasPrefix(c.ID, "speakers-unexpand-")
	case "5122a09d48aed99eb0e4047d342b3b9efae5ffaf":
		return strings.HasPrefix(c.ID, "speakers-settings-")
	case "4c530abcb324ac7a95a9d8848c5c923b9cbdaade", "5b15a34bae0bfcd089991df7bc67efab8d97262e":
		return strings.HasPrefix(c.ID, "staged-promote-") || strings.HasPrefix(c.ID, "staged-writes-")
	case "69400005bb5f258e5367fdc50ce0ecfd237bde0c":
		return strings.HasPrefix(c.ID, "candidate-accept-")
	case "": // Legacy desktop wire vectors have no Python revision.
		return slices.Contains([]string{"desktop-chat-first", "desktop-chat-platform", "desktop-chat-unknown-platform", "desktop-chat-web"}, c.ID)
	}
	return false
}

// Exercise the same successful-commit observer used in replayOne. Drop and
// duplicate each operation independently, including an idempotent delete.
func TestStoreWriteFaults(t *testing.T) {
	t.Parallel()
	var want outcome
	want.Cost.Writes, want.Cost.Deletes = 1, 1
	for _, copies := range [][2]int{{1, 1}, {0, 1}, {2, 1}, {1, 0}, {1, 2}} {
		t.Run(fmt.Sprintf("sets=%d/deletes=%d", copies[0], copies[1]), func(t *testing.T) {
			t.Parallel()
			var meter storeMeter
			b := docstoretest.OpenAccounted(t, docstore.Accounting{Enabled: func(context.Context) bool { return true }, Read: func(string, string, string, int) {}, Write: meter.record})
			ctx := t.Context()
			ref, err := docstore.Doc("users", caseUID, "action_items", "target")
			if err != nil {
				t.Fatal(err)
			}
			for i, n := range copies {
				for range n {
					err := b.Store.Fenced(ctx, admitted{ctx, caseUID}, caseUID, func(tx *docstore.Tx) error {
						if i == 0 {
							return tx.Set(ref, map[string]any{"description": "remove me"})
						}
						return tx.Delete(ref)
					})
					if err != nil {
						t.Fatal(err)
					}
				}
			}
			if err := meter.compare(parityCase{Then: &want}); (err == nil) != (copies == [2]int{1, 1}) {
				t.Fatalf("wrong comparator verdict for %v: %v", copies, err)
			}
		})
	}
}

// Keep the Python regression executable after retiring the broken handler.
func TestActionDeleteSiblings(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../parity/corpus/action-delete/action-delete-siblings.json")
	if err != nil {
		t.Fatal(err)
	}
	var c parityCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if c.When.Method != http.MethodDelete || c.When.Path != "/v1/conversations/c/action-items" || !same(t, normal(t, c.When.JSON), map[string]any{"description": "remove me", "completed": false}) || c.Then == nil || c.Then.Status != http.StatusOK || asObject(c.Then.Body)["status"] != "Ok" {
		t.Fatal("expected successful delete by description")
	}
	const base = "users/" + caseUID + "/"
	docs := c.Then.FirestoreAfter
	for _, id := range []string{"first", "target", "last"} {
		key := base + "action_items/" + id
		value, changed := docs[key]
		if c.Given.Firestore[key] == nil || changed != (id == "target") || value != nil {
			t.Fatalf("unexpected action item delta: %s", key)
		}
		if changed {
			continue
		}
		broken := maps.Clone(docs)
		broken[key] = nil
		if sameStored(broken, docs) {
			t.Fatal("comparator missed an extra sibling deletion")
		}
	}
	const conversation = base + "conversations/c"
	if !slices.Equal(descriptions(t, normal(t, c.Given.Firestore[conversation])), []string{"keep first", "remove me", "keep last"}) || !slices.Equal(descriptions(t, docs[conversation]), []string{"keep first", "keep last"}) {
		t.Fatal("expected only the matching embedded item to disappear")
	}
}

func descriptions(t *testing.T, doc any) []string {
	t.Helper()
	for _, key := range []string{"fields", "structured", "mapValue", "fields", "action_items", "arrayValue", "values"} {
		doc = asObject(doc)[key]
	}
	items, ok := doc.([]any)
	if !ok {
		t.Fatal("missing embedded action items")
	}
	var out []string
	for _, item := range items {
		for _, key := range []string{"mapValue", "fields", "description", "stringValue"} {
			item = asObject(item)[key]
		}
		s, ok := item.(string)
		if !ok {
			t.Fatal("missing description")
		}
		out = append(out, s)
	}
	return out
}

func TestReminderCommitFaults(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		id                                       string
		goWrites, goDeletes, pyWrites, pyDeletes int
	}{
		{"candidate-accept-push-due", 5, 1, 7, 0},
		{"candidate-accept-push-stale-token", 5, 2, 7, 1},
		{"candidate-accept-push-reminder-disabled", 5, 1, 5, 0},
		{"staged-promote-edits-delete", 8, 2, 9, 1},
		{"staged-promote-push-duplicate", 4, 1, 4, 1},
		{"candidate-retry-push-one", 0, 0, 0, 0},
	} {
		c := parityCase{ID: tc.id, Then: &outcome{}}
		for _, delta := range [][4]int{{}, {-1, 0, 0, 0}, {1, 0, 0, 0}, {0, -1, 0, 0}, {0, 1, 0, 0}, {0, 0, -1, 0}, {0, 0, 1, 0}, {0, 0, 0, -1}, {0, 0, 0, 1}} {
			var meter storeMeter
			meter.writes.Store(int64(tc.goWrites + delta[0]))
			meter.deletes.Store(int64(tc.goDeletes + delta[1]))
			c.Then.Cost.Writes = tc.pyWrites + delta[2]
			c.Then.Cost.Deletes = tc.pyDeletes + delta[3]
			if err := meter.compare(c); (err == nil) != (delta == [4]int{}) {
				t.Fatalf("%s delta %v: wrong comparator verdict: %v", tc.id, delta, err)
			}
		}
	}
}

func TestReminderCommitScope(t *testing.T) {
	t.Parallel()
	var meter storeMeter
	meter.writes.Store(5)
	meter.deletes.Store(1)
	c := parityCase{ID: "candidate-accept-push-new", Then: &outcome{}}
	c.Then.Cost.Writes = 7
	if meter.compare(c) == nil {
		t.Fatal("new fixture inherited a reminder adjustment")
	}
	c.ID = "candidate-accept-push-due"
	c.Python.Commit = "69400005bb5f258e5367fdc50ce0ecfd237bde0c"
	meter.writes.Store(7)
	meter.deletes.Store(0)
	if legacyCommitShape(c) || meter.compare(c) == nil {
		t.Fatal("raw equality hid a missing claim delete and extra writes")
	}
}
