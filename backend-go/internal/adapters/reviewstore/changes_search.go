package reviewstore

import (
	"context"
	"encoding/json"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A page whose rows are all hidden is read past. This file bounds that search and lets the next
// request go on where the last one stopped.

const (
	// journalSearch and journalReads bound one request: past either, it starts no further page. A page
	// is 30 rows and the conversations that they name, mostly 32 to 65 reads.
	journalSearch = 8 * time.Second
	journalReads  = 1000
	// markLife is how long a stopped search is remembered.
	markLife = 10 * time.Minute
	// markWait bounds one look at the cache, so that a slow one never holds up the list.
	markWait = 100 * time.Millisecond
)

// Marks is a cache with expiring values. A lost or unreadable value only costs the reads again.
type Marks interface {
	Get(ctx context.Context, key string) (value string, ok bool, err error)
	SetEX(ctx context.Context, key, value string, life time.Duration) error
}

// Remembering makes a search that ran out go on at the next try. Without it, that try starts over.
func (s *ChangesStore) Remembering(marks Marks) *ChangesStore {
	s.marks = marks
	return s
}

// searchMark is the last row that a stopped search looked at. It holds no words of the change.
type searchMark struct {
	Created  time.Time `json:"created"`
	Document string    `json:"document"`
	Damaged  bool      `json:"damaged"` // A row up to here can't be read.
}

func markAt(row docstore.ScanRow) searchMark {
	mark := searchMark{Document: row.Path[strings.LastIndex(row.Path, "/")+1:]}
	if created, dated := row.Fields["created_at"].(time.Time); dated { // The list is ordered by it.
		mark.Created = created
	}
	return mark
}

// after reports whether the list has this row behind the other one.
func (m searchMark) after(other searchMark) bool {
	if m.Created.Equal(other.Created) {
		return m.Document < other.Document
	}
	return m.Created.Before(other.Created)
}

func markKey(uid, cursor string) string {
	return "review:changes:search:" + uid + ":" + journalDocument(cursor)
}

func (s *ChangesStore) mark(ctx context.Context, uid, cursor string) (mark searchMark, found bool) {
	if s.marks == nil {
		return mark, false
	}
	bounded, cancel := context.WithTimeout(ctx, markWait)
	defer cancel()
	stored, ok, err := s.marks.Get(bounded, markKey(uid, cursor))
	if err != nil || !ok || json.Unmarshal([]byte(stored), &mark) != nil {
		return searchMark{}, false
	}
	return mark, mark.Document != "" && !strings.Contains(mark.Document, "/")
}

// furthest is where the search goes on behind the newest page: at once behind it, or where an earlier try
// stopped, if that is further.
func (s *ChangesStore) furthest(ctx context.Context, uid, cursor string, reached searchMark) searchMark {
	if earlier, known := s.mark(ctx, uid, cursor); known && earlier.after(reached) {
		earlier.Damaged = earlier.Damaged || reached.Damaged
		return earlier
	}
	return reached
}

func (s *ChangesStore) remember(ctx context.Context, uid, cursor string, mark searchMark) error {
	if s.marks == nil {
		return nil
	}
	stored, err := json.Marshal(mark)
	if err != nil {
		return err
	}
	bounded, cancel := context.WithTimeout(ctx, markWait)
	defer cancel()
	return s.marks.SetEX(bounded, markKey(uid, cursor), string(stored), markLife)
}

// search is what one request found.
type search struct {
	page    review.ChangesPage
	damaged bool        // It left out a row that can't be read.
	stopped *searchMark // It ran out before it found a change to show, and has no page to go on from.
}

// firstShown reads on from the cursor to the first page with a change to show. It reads the newest page
// anew every time and then goes on behind the rows that an earlier try found hidden. Each try gets at
// least one page further.
func (s *ChangesStore) firstShown(ctx context.Context, tx docstore.TenantReadTx, uid, cursor string) (found search, err error) {
	started := s.clock.Now()
	showDream := sync.OnceValues(func() (bool, error) {
		var user map[string]any
		_, readErr := tx.Get(nil, &user)
		return readErr == nil && s.audience.eligible(uid, user), readErr
	})
	scan, err := journalScan(tx, uid, cursor, started.Add(-journalAge))
	for first := true; err == nil; first = false {
		var rows []docstore.ScanRow
		if rows, err = tx.ScanChildren(nil, scan); err != nil {
			break
		}
		var unread bool
		found.page, unread, err = s.journalPage(tx, uid, rows, showDream)
		found.damaged = found.damaged || unread
		if err != nil || len(found.page.Changes) > 0 || len(rows) <= journalSize {
			break
		}
		reached := markAt(rows[journalSize-1])
		reached.Damaged = found.damaged
		spent := tx.Reads() >= journalReads || s.clock.Now().Sub(started) > journalSearch
		if first {
			reached = s.furthest(ctx, uid, cursor, reached)
			found.damaged = reached.Damaged
		} else if spent {
			if cursor == "" || found.page.NextCursor == nil {
				found.stopped = &reached
			}
			break // The app goes on from a later page, even an empty one.
		}
		scan.After, scan.AfterPath = []any{reached.Created}, "users/"+uid+"/review_changes/"+reached.Document
	}
	return found, err
}
