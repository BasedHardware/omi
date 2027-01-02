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

func (m *storeMeter) compare(want *outcome) error {
	w, d := m.writes.Load(), m.deletes.Load()
	if w != int64(want.Cost.Writes) || d != int64(want.Cost.Deletes) {
		return fmt.Errorf("Firestore writes/deletes: Go %d/%d, Python %d/%d", w, d, want.Cost.Writes, want.Cost.Deletes)
	}
	return nil
}

// These older ports have different commit shapes even on matching final
// documents. They still compare every changed document and tombstone.
// Limit gaps to the original recording revisions. A new recording cannot
// inherit a relaxed count check just by sharing a unit name.
func legacyCommitShape(c parityCase) bool {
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
			if err := meter.compare(&want); (err == nil) != (copies == [2]int{1, 1}) {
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
