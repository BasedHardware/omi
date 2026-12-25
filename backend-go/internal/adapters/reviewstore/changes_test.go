package reviewstore_test

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type journalBench struct {
	store  *reviewstore.ChangesStore
	raw    docstoretest.Bench
	reads  *atomic.Int64
	writes *atomic.Int64
	now    time.Time
}

const journalOwner = "uid-test-journal"

func openJournal(t *testing.T) journalBench {
	t.Helper()
	raw := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	// Use the explicit endpoint to preserve the RPC accounting interceptors.
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(raw.Raw.Doc("users/"+journalOwner).Path, "/")[1]
	reads, writes := &atomic.Int64{}, &atomic.Int64{}
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
		Write:   func(_, _, _ string) { writes.Add(1) },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	return journalBench{
		store: reviewstore.NewChanges(docs, clock.Fixed{T: now}, journalTestSecret(), reviewstore.DreamAudience{}),
		raw:   raw, reads: reads, writes: writes, now: now,
	}
}

func journalTestSecret() string { return "test-encryption-secret-for-e2e-testing-32chars!" }

func journalID(cursor string) string {
	sum := sha256.Sum256([]byte(cursor))
	return hex.EncodeToString(sum[:])
}

func (b journalBench) seed(t *testing.T, path string, row map[string]any) {
	t.Helper()
	if _, err := b.raw.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func (b journalBench) row(t *testing.T, owner, id string, at time.Time, fields map[string]any) {
	t.Helper()
	row := map[string]any{"created_at": at, "change": map[string]any{
		"change_id": id, "kind": "other", "title": "Journal entry", "created_at": at,
	}}
	maps.Copy(row, fields)
	b.seed(t, "users/"+owner+"/review_changes/"+journalID(id), row)
}

func (b journalBench) page(t *testing.T, cursor string, reads int64) (review.ChangesPage, error) {
	t.Helper()
	b.reads.Store(0)
	b.writes.Store(0)
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), cursor)
	if b.reads.Load() != reads || b.writes.Load() != 0 {
		t.Fatalf("cursor %q: %d reads, %d writes; want %d reads and zero writes (error %v)",
			cursor, b.reads.Load(), b.writes.Load(), reads, err)
	}
	return page, err
}

func TestJournalChangesPhysicalCursorAndReadBudget(t *testing.T) {
	b := openJournal(t)
	ids := make([]string, 35)
	for i := range ids {
		ids[i] = fmt.Sprintf("change-ß-%02d", i)
	}
	slices.SortFunc(ids, func(a, b string) int { return strings.Compare(journalID(b), journalID(a)) })
	for i, id := range ids {
		fields := map[string]any{}
		switch i {
		case 0:
			fields["edit_key"] = "dream:change"
		case 1:
			fields["edit_key"] = "agent:change"
		case 29, 30:
			fields["phase"] = "undo"
		}
		b.row(t, journalOwner, id, b.now, fields)
	}
	b.seed(t, "users/"+journalOwner, map[string]any{"dream_canary": true})
	b.row(t, "uid-test-foreign", "foreign", b.now.Add(time.Hour), nil)
	b.row(t, journalOwner, "expired", b.now.Add(-30*24*time.Hour-time.Second), nil)
	b.row(t, journalOwner, "exact-window", b.now.Add(-30*24*time.Hour), nil)

	first, err := b.page(t, "", 33)
	assertJournalPage(t, first, err, ids[2:29], ids[29])
	second, err := b.page(t, ids[29], 8)
	assertJournalPage(t, second, err, append(slices.Clone(ids[31:]), "exact-window"), "")
	maxPage, err := b.page(t, ids[0], 34)
	assertJournalPage(t, maxPage, err, ids[2:29], ids[30])
	last, err := b.page(t, "exact-window", 3)
	assertJournalPage(t, last, err, nil, "")
	for _, cursor := range []string{"expired", "unknown"} {
		_, err := b.page(t, cursor, 2)
		assertJournalError(t, err, 409)
	}
}

func assertJournalPage(t *testing.T, page review.ChangesPage, err error, want []string, cursor string) {
	t.Helper()
	if err != nil || page.Changes == nil || len(page.Changes) != len(want) {
		t.Fatalf("page = %+v, err = %v, want %v", page, err, want)
	}
	for i, change := range page.Changes {
		if change.ID != want[i] || change.Refs == nil {
			t.Fatalf("change %d = %+v, want %q with initialized refs", i, change, want[i])
		}
	}
	if (page.NextCursor == nil && cursor != "") ||
		(page.NextCursor != nil && (cursor == "" || *page.NextCursor != cursor)) {
		t.Fatalf("next_cursor = %v, want %q", page.NextCursor, cursor)
	}
}

func assertJournalError(t *testing.T, err error, status int) {
	t.Helper()
	refusal, ok := errors.AsType[*apix.Error](err)
	if !ok || refusal.Status != status {
		t.Fatalf("error = %v, want status %d", err, status)
	}
}

func TestJournalChangesEmptyAndDeletionFence(t *testing.T) {
	b := openJournal(t)
	empty, err := b.page(t, "", 2)
	assertJournalPage(t, empty, err, nil, "")
	b.raw.Mark(t, journalOwner, map[string]any{"wipe_status": "deleting"})
	_, err = b.page(t, "foreign", 1)
	assertJournalError(t, err, 503)
}

func TestJournalChangesDecodesEnvelopeAndRefusesCorruptLookahead(t *testing.T) {
	b := openJournal(t)
	const id = "opaque-🎷"
	codec := crypt.New(journalTestSecret())
	sealed, err := codec.Seal(journalOwner, []byte(`{
		"change_id":"opaque-🎷","kind":"title_conversation","title":"Synthetic edit","edit_kind":"title",
		"created_at":{"__review_datetime__":"2026-12-11T07:00:00.000123+00:00"},
		"before":"Straße","after":"Gasse","refs":[{"type":"conversation","id":"synthetic","label":"Demo"}]
	}`))
	if err != nil {
		t.Fatal(err)
	}
	b.row(t, journalOwner, id, b.now, map[string]any{"change": map[string]any{"review_encrypted_v1": sealed}})
	page, err := b.page(t, "", 3)
	assertJournalPage(t, page, err, []string{id}, "")
	got := page.Changes[0]
	if got.CreatedAt != "2026-12-11T07:00:00.000123Z" || got.Diff == nil ||
		got.Diff.GroupKey == nil || *got.Diff.GroupKey != "title|strasse|gasse" {
		t.Fatalf("decoded journal = %+v, diff = %+v", got, got.Diff)
	}
	for i := 1; i < 30; i++ {
		b.row(t, journalOwner, fmt.Sprint(i), b.now.Add(-time.Duration(i)*time.Minute), nil)
	}
	b.row(t, journalOwner, "corrupt", b.now.Add(-30*time.Minute), map[string]any{
		"phase": "undo", "change": map[string]any{"review_encrypted_v1": "unreadable"},
	})
	_, err = b.page(t, "", 32)
	assertJournalError(t, err, 500)
}

func TestJournalSkipsAudienceForFilteredRows(t *testing.T) {
	b := openJournal(t)
	b.row(t, journalOwner, "hidden", b.now, map[string]any{"edit_key": "dream:change", "phase": "undo"})
	page, err := b.page(t, "", 2)
	assertJournalPage(t, page, err, nil, "")
	if page.Changes == nil {
		t.Fatal("empty changes must serialize as []")
	}
}

func TestJournalHidesChangesFromDeletedConversations(t *testing.T) {
	b := openJournal(t)
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/deleted", map[string]any{"deleted_at": b.now})
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/merged", map[string]any{"sync_merged_into": "live"})
	b.seed(t, "users/uid-test-foreign/deleted_conversations/live", map[string]any{"deleted_at": b.now})
	refs := func(kind string, ids ...string) map[string]any {
		var out []any
		for _, id := range ids {
			out = append(out, map[string]any{"type": kind, "id": id, "label": "Demo"})
		}
		return map[string]any{"change": map[string]any{"kind": "title_conversation", "title": "Journal entry", "created_at": b.now, "refs": out}}
	}
	edit := func(collection, id string) map[string]any {
		return map[string]any{"edits": []any{map[string]any{"collection": collection, "document_id": id}}}
	}
	for i, row := range []struct {
		id     string
		fields map[string]any
	}{
		{"ref-deleted", refs("conversation", "deleted")},
		{"ref-live", refs("conversation", "live")},
		{"ref-mixed", refs("conversation", "live", "deleted")},
		{"ref-merged", refs("conversation", "merged")},
		{"ref-task", refs("task", "deleted")},
		{"edit-deleted", edit("conversations", "deleted")},
		{"edit-live", edit("conversations", "live")},
		{"edit-task", edit("action_items", "deleted")},
		{"transcript-deleted", map[string]any{"transcript_overlay": map[string]any{"conversation_id": "deleted"}}},
		{"transcript-live", map[string]any{"transcript_overlay": map[string]any{"conversation_id": "live"}}},
		{"no-source", nil},
		// Not shown for another reason, so its marker is not read.
		{"undone", map[string]any{"phase": "undo", "transcript_overlay": map[string]any{"conversation_id": "only-undone"}}},
	} {
		if change, ok := row.fields["change"].(map[string]any); ok {
			change["change_id"] = row.id
		}
		b.row(t, journalOwner, row.id, b.now.Add(-time.Duration(i)*time.Minute), row.fields)
	}
	// Twelve journal rows, the account marker, and one marker per distinct conversation.
	page, err := b.page(t, "", 12+1+3)
	assertJournalPage(t, page, err, []string{"ref-live", "ref-task", "edit-live", "edit-task", "transcript-live", "no-source"}, "")
}

func TestJournalPagesAcrossDeletedConversations(t *testing.T) {
	b := openJournal(t)
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/deleted", map[string]any{"deleted_at": b.now})
	ids := make([]string, 65)
	for i := range ids {
		ids[i] = fmt.Sprintf("change-%02d", i)
		fields := map[string]any{}
		if i >= 25 && i < 60 { // The end of page one and all of page two.
			fields["transcript_overlay"] = map[string]any{"conversation_id": "deleted"}
		}
		b.row(t, journalOwner, ids[i], b.now.Add(-time.Duration(i)*time.Minute), fields)
	}
	first, err := b.page(t, "", 31+1+1)
	assertJournalPage(t, first, err, ids[:25], ids[29])
	second, err := b.page(t, ids[29], 31+2+1)
	assertJournalPage(t, second, err, nil, ids[59])
	third, err := b.page(t, ids[59], 5+2)
	assertJournalPage(t, third, err, ids[60:], "")
}

func TestJournalFailsWhenAMarkerCannotBeRead(t *testing.T) {
	b := openJournal(t)
	b.row(t, journalOwner, "plain", b.now, nil)
	// Firestore refuses a reserved ID, so this marker cannot be read.
	b.row(t, journalOwner, "unreadable", b.now, map[string]any{
		"transcript_overlay": map[string]any{"conversation_id": "__reserved__"},
	})
	page, err := b.page(t, "", 3)
	if err == nil || page.Changes != nil {
		t.Fatalf("page = %+v, err = %v; want an error and no changes", page, err)
	}
}
