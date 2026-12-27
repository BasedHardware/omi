package reviewstore_test

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// heldMarks is a cache in memory. broken makes every call fail.
type heldMarks struct {
	values map[string]string
	lives  []time.Duration
	broken bool
}

func (m *heldMarks) Get(_ context.Context, key string) (string, bool, error) {
	if m.broken {
		return "", false, errors.New("cache down")
	}
	value, ok := m.values[key]
	return value, ok, nil
}

func (m *heldMarks) SetEX(_ context.Context, key, value string, life time.Duration) error {
	if m.broken {
		return errors.New("cache down")
	}
	m.values[key] = value
	m.lives = append(m.lives, life)
	return nil
}

// hidden writes count changes, one a minute, each naming its own conversation that is not there. The
// one after them is shown.
func (b journalBench) hidden(t *testing.T, count int) (ids []string) {
	t.Helper()
	writer := b.raw.Raw.BulkWriter(t.Context())
	written := make([]func() error, 0, count+1)
	for i := range count + 1 {
		at := b.now.Add(-time.Duration(i) * time.Minute)
		ids = append(ids, fmt.Sprintf("change-%03d", i))
		row := map[string]any{"created_at": at, "change": map[string]any{
			"change_id": ids[i], "kind": "other", "title": "Journal entry", "created_at": at,
		}}
		if i < count {
			row["transcript_overlay"] = map[string]any{"conversation_id": fmt.Sprintf("gone-%03d", i)}
		}
		job, err := writer.Set(b.raw.Raw.Doc("users/"+journalOwner+"/review_changes/"+journalID(ids[i])), row)
		if err != nil {
			t.Fatal(err)
		}
		written = append(written, func() error {
			_, err := job.Results()
			return err
		})
	}
	writer.End()
	for _, result := range written {
		if err := result(); err != nil {
			t.Fatal(err)
		}
	}
	return ids
}

// try asks for a page and returns what it cost. The page is nil if the answer is to try again.
func (b journalBench) try(t *testing.T, store *reviewstore.ChangesStore, cursor string) (page *review.ChangesPage, reads int64) {
	t.Helper()
	b.reads.Store(0)
	b.writes.Store(0)
	got, err := store.Changes(t.Context(), apitest.CallForTest(t, journalOwner), cursor)
	if b.writes.Load() != 0 {
		t.Fatalf("the journal was written %d times", b.writes.Load())
	}
	if err == nil {
		return &got, b.reads.Load()
	}
	if refusal, refused := errors.AsType[*apix.Error](err); !refused || refusal.Status != 503 || refusal.Header["Retry-After"] == "" || got.Changes != nil {
		t.Fatalf("page = %+v, err = %v; want a retryable 503", got, err)
	}
	return nil, b.reads.Load()
}

// ceiling is journalReads, and the page that was begun before it.
const ceiling = 1000 + 65

func TestJournalFindsAChangeBehindTwoHundredHiddenOnes(t *testing.T) {
	b := openJournal(t)
	ids := b.hidden(t, 200)
	page, reads := b.try(t, b.store, "")
	if page == nil || reads > 500 {
		t.Fatalf("page = %+v after %d reads", page, reads)
	}
	assertJournalPage(t, *page, nil, ids[200:], "")
}

func TestJournalStopsAtItsReadsAndTheNextTryGoesOn(t *testing.T) {
	b := openJournal(t)
	ids := b.hidden(t, 700)
	marks := &heldMarks{values: map[string]string{}}
	store := b.withClock(clock.Fixed{T: b.now}).Remembering(marks)

	page, first := b.try(t, store, "")
	if page != nil || first < 1000 || first > ceiling {
		t.Fatalf("page = %+v after %d reads; want a retry at the ceiling", page, first)
	}
	page, second := b.try(t, store, "")
	if page == nil || second >= first {
		t.Fatalf("page = %+v after %d reads; want the rest only", page, second)
	}
	assertJournalPage(t, *page, nil, ids[700:], "")

	// What came in the meantime is shown first, because every try reads the newest page anew.
	b.row(t, journalOwner, "new", b.now, nil)
	page, _ = b.try(t, store, "")
	if page == nil || len(page.Changes) != 1 || page.Changes[0].ID != "new" {
		t.Errorf("page = %+v; want the new change", page)
	}
	for _, life := range marks.lives {
		if life != 10*time.Minute {
			t.Errorf("remembered for %v", life)
		}
	}
	for key, value := range marks.values {
		if strings.Contains(value, "gone-") || strings.Contains(value, "Journal entry") || !strings.Contains(key, journalOwner) {
			t.Errorf("remembered %s = %s", key, value)
		}
	}
}

func TestJournalGetsFurtherWithEverySlowTry(t *testing.T) {
	b := openJournal(t)
	ids := b.hidden(t, 200)
	marks := &heldMarks{values: map[string]string{}}
	seen := map[string]bool{}
	for try := 1; ; try++ {
		page, reads := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), "")
		if page != nil {
			assertJournalPage(t, *page, nil, ids[200:], "")
			break
		}
		at := slices.Collect(maps.Values(marks.values))
		if len(at) != 1 || seen[at[0]] || try > 7 || reads > 200 {
			t.Fatalf("try %d stopped at %v after %d reads", try, at, reads)
		}
		seen[at[0]] = true
	}
	if len(seen) == 0 {
		t.Error("no try ran out of time")
	}
}

// Without the cache a try starts over, and its answer is the same.
func TestJournalSearchDoesNotNeedItsCache(t *testing.T) {
	b := openJournal(t)
	b.hidden(t, 200)
	for name, marks := range map[string]*heldMarks{
		"down":    {broken: true},
		"damaged": {values: map[string]string{"review:changes:search:" + journalOwner + ":" + journalID(""): `{"document":"a/b"}`}},
	} {
		if page, reads := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), ""); page != nil || reads > 200 {
			t.Errorf("%s: page = %+v after %d reads; want a retry", name, page, reads)
		}
	}
}

// A row that can't be read is not forgotten between two tries: with nothing else to show, the answer is
// an error and not an empty list.
func TestJournalRemembersADamagedRow(t *testing.T) {
	b := openJournal(t)
	ids := b.hidden(t, 100)
	b.seed(t, "users/"+journalOwner+"/review_changes/"+journalID(ids[40]), map[string]any{
		"created_at": b.now.Add(-40 * time.Minute), "change": "damaged",
	})
	b.seed(t, "users/"+journalOwner+"/review_changes/"+journalID(ids[100]), map[string]any{
		"created_at": b.now.Add(-100 * time.Minute), "transcript_overlay": map[string]any{"conversation_id": "gone"},
		"change": map[string]any{"change_id": ids[100], "kind": "other", "title": "Journal entry", "created_at": b.now},
	})
	marks := &heldMarks{values: map[string]string{}}
	for range 2 {
		if page, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), ""); page != nil {
			t.Fatalf("page = %+v; want a retry", page)
		}
	}
	_, err := b.withClock(&ticking{now: b.now}).Remembering(marks).Changes(t.Context(), apitest.CallForTest(t, journalOwner), "")
	assertJournalError(t, err, 500)
}

// A later page of rows that can't be read names no next one, so the server remembers where it stopped there
// too. The first page has its own place.
func TestJournalGoesOnFromALaterPageWithoutAnotherOne(t *testing.T) {
	b := openJournal(t)
	ids := b.journal(t, 130, func(int) map[string]any { return nil })
	for i := 30; i < 125; i++ {
		b.seed(t, "users/"+journalOwner+"/review_changes/"+journalID(ids[i]), map[string]any{
			"created_at": b.now.Add(-time.Duration(i) * time.Minute), "change": "damaged",
		})
	}
	marks := &heldMarks{values: map[string]string{}}
	for range 2 {
		if page, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), ids[29]); page != nil {
			t.Fatalf("page = %+v; want a retry", page)
		}
	}
	page, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), ids[29])
	if page == nil {
		t.Fatal("the third try started over")
	}
	assertJournalPage(t, *page, nil, ids[125:], "")
	first, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(marks), "")
	if first == nil {
		t.Fatal("the first page is not there")
	}
	assertJournalPage(t, *first, nil, ids[:30], ids[29])
}

func TestJournalSearchIsRememberedInRedis(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	b := openJournal(t)
	ids := b.hidden(t, 100)
	key := "review:changes:search:" + journalOwner + ":" + journalID("")
	drop := func() {
		if _, err := client.Del(context.WithoutCancel(t.Context()), key); err != nil {
			t.Error(err)
		}
	}
	drop()
	t.Cleanup(drop)
	for range 2 {
		if page, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(client), ""); page != nil {
			t.Fatalf("page = %+v; want a retry", page)
		}
	}
	if life, exists, expires, err := client.TTL(t.Context(), key); err != nil || !exists || !expires || life > 10*time.Minute {
		t.Errorf("remembered for %v (%v, %v, %v)", life, exists, expires, err)
	}
	page, _ := b.try(t, b.withClock(&ticking{now: b.now}).Remembering(client), "")
	if page == nil {
		t.Fatal("the third try started over")
	}
	assertJournalPage(t, *page, nil, ids[100:], "")
}
