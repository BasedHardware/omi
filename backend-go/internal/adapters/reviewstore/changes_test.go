package reviewstore_test

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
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
	store *reviewstore.ChangesStore
	// withClock is the same store on another clock.
	withClock func(clock.Clock) *reviewstore.ChangesStore
	after     map[string]func() // Runs when a read of this collection returned.
	raw       docstoretest.Bench
	reads     *atomic.Int64
	writes    *atomic.Int64
	now       time.Time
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
	after := make(map[string]func())
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, count int) {
			reads.Add(int64(count))
			if then := after[collection]; then != nil {
				then()
			}
		},
		Write: func(_, _, _ string) { writes.Add(1) },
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
	withClock := func(clk clock.Clock) *reviewstore.ChangesStore {
		return reviewstore.NewChanges(docs, clk, journalTestSecret(), reviewstore.DreamAudience{})
	}
	return journalBench{
		store: withClock(clock.Fixed{T: now}), withClock: withClock,
		after: after, raw: raw, reads: reads, writes: writes, now: now,
	}
}

// ticking is a clock on which five seconds pass between two looks.
type ticking struct {
	clock.System
	now time.Time
}

func (c *ticking) Now() time.Time {
	c.now = c.now.Add(5 * time.Second)
	return c.now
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

// quotedAt is when the conversation of every quote in these tests began.
var quotedAt = time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)

func (b journalBench) conversation(t *testing.T, id string) {
	t.Helper()
	b.seed(t, "users/"+journalOwner+"/conversations/"+id, quotedRow(nil))
}

// quotedRow is the row of the conversation that every quote in these tests comes from.
func quotedRow(fields map[string]any) map[string]any {
	row := map[string]any{"started_at": quotedAt, "structured": map[string]any{"title": "Secret title"}}
	maps.Copy(row, fields)
	return row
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

func TestJournalChangesDecodesEnvelopeBeforeACorruptLookahead(t *testing.T) {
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
	b.conversation(t, "synthetic")
	page, err := b.page(t, "", 4)
	assertJournalPage(t, page, err, []string{id}, "")
	got := page.Changes[0]
	if got.CreatedAt != "2026-12-11T07:00:00.000123Z" || got.Diff == nil ||
		got.Diff.GroupKey == nil || *got.Diff.GroupKey != "title|strasse|gasse" {
		t.Fatalf("decoded journal = %+v, diff = %+v", got, got.Diff)
	}
	ids := []string{id}
	for i := 1; i < 30; i++ {
		ids = append(ids, fmt.Sprint(i))
		b.row(t, journalOwner, ids[i], b.now.Add(-time.Duration(i)*time.Minute), nil)
	}
	b.row(t, journalOwner, "corrupt", b.now.Add(-30*time.Minute), map[string]any{
		"phase": "undo", "change": map[string]any{"review_encrypted_v1": "unreadable"},
	})
	page, err = b.page(t, "", 34)
	assertJournalPage(t, page, err, ids, "29")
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

// seal encrypts each field, as the Python writers store it.
func seal(t *testing.T, fields map[string]any) map[string]any {
	t.Helper()
	codec := crypt.New(journalTestSecret())
	for name, value := range fields {
		plain, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		sealed, err := codec.Seal(journalOwner, plain)
		if err != nil {
			t.Fatal(err)
		}
		fields[name] = map[string]any{"review_encrypted_v1": sealed}
	}
	return fields
}

func TestJournalHidesChangesFromDeletedConversations(t *testing.T) {
	b := openJournal(t)
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/deleted", map[string]any{"deleted_at": b.now})
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/merged", map[string]any{"sync_merged_into": "live"})
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/only-memory", map[string]any{"deleted_at": b.now})
	b.seed(t, "users/uid-test-foreign/deleted_conversations/live", map[string]any{"deleted_at": b.now})
	b.conversation(t, "live")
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
	cleanup := func(evidence ...any) map[string]any {
		return map[string]any{"memory_hygiene": map[string]any{"edit": map[string]any{"evidence": evidence}}}
	}
	memory := func(conversations ...any) map[string]any {
		var evidence []any
		for _, id := range conversations {
			evidence = append(evidence, map[string]any{"source_type": "conversation", "conversation_id": id})
		}
		return map[string]any{"content": "Fixture", "evidence": evidence}
	}
	// saved is evidence that names its conversation only as the source.
	saved := func(source, id string) map[string]any {
		return map[string]any{"content": "Fixture", "evidence": []any{
			map[string]any{"source_type": source, "source_id": id, "conversation_id": nil},
		}}
	}
	rows := []struct {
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
		{"cleanup-deleted", cleanup("memories/one", "conversations/live#s1", "conversations/deleted#s2")},
		{"cleanup-sealed-deleted", seal(t, cleanup("conversations/deleted"))},
		{"cleanup-live", cleanup("conversations/live#s1", "memories/deleted")},
		{"rewrite-deleted", map[string]any{"before": memory("only-memory")}},
		{"rewrite-mixed", map[string]any{"before": memory("deleted", "live")}},
		{"rewrite-source-deleted", map[string]any{"before": saved("conversation", "deleted")}},
		{"rewrite-source-live", map[string]any{"before": saved("conversation", "live")}},
		{"rewrite-other-source", map[string]any{"before": saved("memory", "deleted")}},
		{"rewrite-no-source", map[string]any{"before": memory(nil)}},
		{"merge-deleted", map[string]any{"before": []any{memory("deleted"), memory("merged")}}},
		{"merge-sealed-deleted", seal(t, map[string]any{"before": []any{memory("deleted"), memory("merged")}})},
		// The change shows the words of both memories.
		{"merge-one-deleted", map[string]any{"before": []any{memory("live"), memory("deleted")}}},
		{"merge-mixed", map[string]any{"before": []any{memory("deleted", "live"), memory("live"), memory(nil)}}},
		{"no-source", nil},
		// Firestore stores no conversation under these IDs, so only the other sources count.
		{"cleanup-invalid", cleanup("conversations/a/b", "conversations/..", "conversations/__x__")},
		{"cleanup-invalid-deleted", cleanup("conversations/a/b", "conversations/deleted")},
		{"rewrite-invalid", map[string]any{"before": memory("a/b", "..", "__x__")}},
		{"rewrite-invalid-deleted", map[string]any{"before": memory("a/b", "deleted")}},
		// Not shown for another reason, so its marker is not read.
		{"undone", map[string]any{"phase": "undo", "transcript_overlay": map[string]any{"conversation_id": "only-undone"}}},
	}
	for i, row := range rows {
		if change, ok := row.fields["change"].(map[string]any); ok {
			change["change_id"] = row.id
		}
		b.row(t, journalOwner, row.id, b.now.Add(-time.Duration(i)*time.Minute), row.fields)
	}
	b.seed(t, "users/"+journalOwner+"/action_items/deleted", map[string]any{"conversation_id": "live"})
	// The journal rows, the account marker, one task, one marker per distinct conversation, and the marks of those left.
	page, err := b.page(t, "", int64(len(rows)+1+1+4+1))
	assertJournalPage(t, page, err, []string{
		"ref-live", "ref-task", "edit-live", "edit-task", "transcript-live", "cleanup-live",
		"rewrite-mixed", "rewrite-source-live", "rewrite-other-source", "rewrite-no-source", "merge-mixed", "no-source",
		"cleanup-invalid", "rewrite-invalid",
	}, "")
}

// journal stores count changes, newest first; hidden says which ones the owner must not see.
func (b journalBench) journal(t *testing.T, count int, hidden func(int) map[string]any) (ids []string) {
	t.Helper()
	b.seed(t, "users/"+journalOwner+"/deleted_conversations/deleted", map[string]any{"deleted_at": b.now})
	for i := range count {
		ids = append(ids, fmt.Sprintf("change-%03d", i))
		b.row(t, journalOwner, ids[i], b.now.Add(-time.Duration(i)*time.Minute), hidden(i))
	}
	return ids
}

var deletedSource = map[string]any{"transcript_overlay": map[string]any{"conversation_id": "deleted"}}

func TestJournalPagesAcrossDeletedConversations(t *testing.T) {
	b := openJournal(t)
	ids := b.journal(t, 65, func(i int) map[string]any {
		if i >= 25 && i < 60 { // The end of page one and all of page two.
			return deletedSource
		}
		return nil
	})
	first, err := b.page(t, "", 31+1+1)
	assertJournalPage(t, first, err, ids[:25], ids[29])
	// Page two has nothing to show, so the same request goes on to page three.
	second, err := b.page(t, ids[29], (31+2+1)+5)
	assertJournalPage(t, second, err, ids[60:], "")
}

func TestJournalReadsPastHiddenPages(t *testing.T) {
	b := openJournal(t)
	ids := b.journal(t, 100, func(i int) map[string]any {
		if i < 35 {
			return deletedSource
		}
		return nil
	})
	first, err := b.page(t, "", (31+1+1)+(31+1))
	assertJournalPage(t, first, err, ids[35:60], ids[59])
	second, err := b.page(t, ids[59], 31+2)
	assertJournalPage(t, second, err, ids[60:90], ids[89])
	third, err := b.page(t, ids[89], 10+2)
	assertJournalPage(t, third, err, ids[90:], "")
}

func TestJournalReadsPastEveryHiddenPage(t *testing.T) {
	b := openJournal(t)
	ids := b.journal(t, 302, func(i int) map[string]any {
		switch {
		case i >= 300:
			return nil
		case i%2 == 0:
			return map[string]any{"edit_key": "dream:change"}
		default:
			return deletedSource
		}
	})
	b.seed(t, "users/"+journalOwner, map[string]any{"dream_canary": true}) // Hides Dream rows.
	// Ten hidden pages with one marker each, the account marker, the profile once, and the last page.
	first, err := b.page(t, "", 10*(31+1)+1+1+2)
	assertJournalPage(t, first, err, ids[300:], "")

	// A first page is never empty with more behind it. A later one can be: the app goes on from there.
	b.store = b.withClock(&ticking{now: b.now})
	page, err := b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	if refusal, refused := errors.AsType[*apix.Error](err); !refused || refusal.Status != 503 || page.Changes != nil {
		t.Errorf("page = %+v, err = %v; want a retryable 503", page, err)
	}
	page, err = b.store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), ids[29])
	assertJournalPage(t, page, err, nil, ids[89])
}

func TestJournalFailsWhenAMarkerCannotBeRead(t *testing.T) {
	b := openJournal(t)
	b.row(t, journalOwner, "plain", b.now, nil)
	// More conversations than one page can check.
	edits := make([]any, 5001)
	for i := range edits {
		edits[i] = map[string]any{"collection": "conversations", "document_id": fmt.Sprint(i)}
	}
	b.row(t, journalOwner, "unreadable", b.now, seal(t, map[string]any{"edits": edits}))
	page, err := b.page(t, "", 3)
	if err == nil || page.Changes != nil {
		t.Fatalf("page = %+v, err = %v; want an error and no changes", page, err)
	}

	// A read that fails is worth a retry. The page checks the marker of a conversation, then the newest one.
	speech := func(id string) map[string]any {
		return map[string]any{"change": map[string]any{"change_id": id, "context": map[string]any{"segments": []any{}}}}
	}
	b.row(t, journalOwner, "plain", b.now.Add(time.Minute), speech("plain"))
	named := speech("unreadable")
	named["transcript_overlay"] = map[string]any{"conversation_id": "live"}
	b.row(t, journalOwner, "unreadable", b.now, named)
	ctx, cancel := context.WithCancel(t.Context())
	b.after["users/deleted_conversations"] = cancel
	page, err = b.store.Changes(ctx, apitest.CallForTest(t, journalOwner), "")
	refusal, refused := errors.AsType[*apix.Error](err)
	if ctx.Err() == nil || !refused || refusal.Status != 503 || refusal.Header["Retry-After"] == "" || page.Changes != nil {
		t.Errorf("page = %+v, err = %v; want a retryable 503", page, err)
	}
}
