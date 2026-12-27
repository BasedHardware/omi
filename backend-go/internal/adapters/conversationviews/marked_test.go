package conversationviews

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (f listFixture) mark(ids ...string) {
	f.t.Helper()
	for _, id := range ids {
		f.seed("deleted_conversations/"+id, map[string]any{"deleted_at": listNow})
	}
}

// wantUnread is the answer when nobody knows whether the owner deleted the conversation: a
// counted, retryable 503. The phone keeps what it shows on it, and drops the row on a 404 or an
// empty page.
func wantUnread(t *testing.T, res *httptest.ResponseRecorder, counted float64) {
	t.Helper()
	if res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "2" || counted != 1 {
		t.Errorf("unread marker: %d retry %q %s, counted %v", res.Code, res.Header().Get("Retry-After"), res.Body, counted)
	}
}

// An interrupted delete leaves the marker and the row. Both detail reads answer as if the row
// were gone; another conversation's marker, or another owner's, changes nothing.
func TestDetailHidesAMarkedRow(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("live", listNow.Add(-time.Hour), nil)
	f.capture("marked", listNow.Add(-time.Hour), nil)
	f.capture("locked", listNow.Add(-time.Hour), map[string]any{"is_locked": true})
	f.capture("renamed", listNow.Add(-time.Hour), map[string]any{"id": "marked"})
	f.mark("marked", "locked")
	if _, err := f.bench.Raw.Doc("users/other/deleted_conversations/live").Set(t.Context(), map[string]any{"deleted_at": listNow}); err != nil {
		t.Fatal(err)
	}
	for _, query := range []string{poll, ""} {
		if res := f.detail("live", query); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"live"`) {
			t.Errorf("live %q: %d %s", query, res.Code, res.Body)
		}
		for _, id := range []string{"marked", "locked", "renamed"} {
			if res := f.detail(id, query); res.Code != http.StatusNotFound || res.Body.String() != `{"detail":"Conversation not found"}` {
				t.Errorf("%s %q: %d %s", id, query, res.Code, res.Body)
			}
		}
	}
}

// unreadMarkers fails every deletion marker read.
type unreadMarkers struct{ readmodel.Source }

func (unreadMarkers) Tombstoned(string) (bool, error) { return false, readmodel.ErrMarkerUnread }

func TestDetailMarkerUnread(t *testing.T) {
	t.Parallel()
	for _, query := range []string{poll, ""} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.store.list.source = func(src readmodel.Source) readmodel.Source { return unreadMarkers{src} }
		f.capture("live", listNow.Add(-time.Hour), nil)
		wantUnread(t, f.detail("live", query), f.refusedDetail(reasonMarkerUnread))
	}
}

// The capture poll asks for one row, so a deleted capture in front would hide the live one.
func TestListServesTheLiveRowBehindMarkedOnes(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for i, id := range []string{"newest", "newer", "live", "older"} {
		f.capture(id, listNow.Add(-time.Duration(i+1)*time.Minute), nil)
	}
	f.mark("newest", "newer")
	res := f.poll("")
	if body := res.Body.String(); res.Code != http.StatusOK || !strings.Contains(body, `"id":"live"`) || strings.Contains(body, `"id":"newe`) {
		t.Fatalf("poll: %d %s", res.Code, body)
	}
	// Two hidden rows and the served one: the next page starts after them.
	if size := res.Header().Get("X-Omi-Conversation-Page-Size"); size != "3" {
		t.Errorf("page size %q, want the 3 storage rows the page consumed", size)
	}
	f.mark("live", "older")
	if res = f.poll(""); res.Code != http.StatusOK || res.Body.String() != "[]" || res.Header().Get("X-Omi-Has-More") == "true" {
		t.Errorf("only deleted captures: %d %s %v", res.Code, res.Body, res.Header())
	}
}

// Accounts hold hundreds of deleted rows. The page behind them reads each row and marker once
// more, not once per deleted row.
func TestListManyMarkedRowsStayLinear(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	const deleted = 60
	for i := range deleted {
		id := fmt.Sprintf("gone%02d", i)
		f.capture(id, listNow.Add(-time.Duration(i+1)*time.Minute), nil)
		f.mark(id)
	}
	f.capture("live", listNow.Add(-2*time.Hour), nil)
	metered, reads := meteredStore(t, f.bench)
	f.store.docs = metered
	if res := f.poll(""); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"live"`) {
		t.Fatalf("poll: %d %s", res.Code, res.Body)
	}
	if want := (readTally{deleted + 2, deleted + 1}); *reads != want {
		t.Errorf("read %+v, want %+v", *reads, want)
	}
}

// Every filter and page size hides a marked row: the lean refill behind a hidden run, the archive
// scan and a stored id that is not the document's.
func TestListHidesMarkedRowsInEveryShape(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.LeanSkip = true })
	at := listNow
	add := func(id string, fields map[string]any) {
		at = at.Add(-time.Minute)
		f.capture(id, at, fields)
	}
	add("a", nil)
	for _, id := range []string{"r1", "r2", "r3"} {
		add(id, map[string]any{"deleted": true})
	}
	add("marked", nil)
	add("alias", map[string]any{"id": "marked-alias"})
	add("b", nil)
	f.mark("marked", "marked-alias")
	for _, query := range []string{"limit=2", "limit=2&include_discarded=true", "limit=50"} {
		res := f.poll("statuses=in_progress&offset=0&" + query)
		body := res.Body.String()
		if res.Code != http.StatusOK || strings.Contains(body, `"id":"marked`) || !strings.Contains(body, `"id":"a"`) || !strings.Contains(body, `"id":"b"`) {
			t.Errorf("%s: %d %s", query, res.Code, body)
		}
	}
}

// A deleted row Go cannot decode must not fail the page the live row is on, nor may a live one: the
// pages are the same with and without the marker.
func TestListBrokenRowCannotFailThePage(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("broken", listNow.Add(-time.Minute), map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "broken", "parts": []any{strings.Repeat("a", 64)}, "tail": multipartBlob(t, "tail"),
	}})
	f.capture("live", listNow.Add(-time.Hour), nil)
	if res := f.poll(""); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"live"`) {
		t.Errorf("a live broken row: %d %s", res.Code, res.Body)
	}
	f.mark("broken")
	if res := f.poll(""); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"live"`) {
		t.Errorf("a deleted broken row: %d %s", res.Code, res.Body)
	}
}

// badDocumentID serves rows under an id no marker can be read for, as a failed marker read.
type badDocumentID struct{ readmodel.Source }

func (b badDocumentID) Window(q readmodel.Query, each func(readmodel.Stored) (bool, error)) error {
	return b.Source.Window(q, func(st readmodel.Stored) (bool, error) {
		st.ID = "a/b"
		return each(st)
	})
}

// A page whose markers cannot be read is never an empty or a partial page.
func TestListMarkerUnread(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.list.source = func(src readmodel.Source) readmodel.Source { return badDocumentID{src} }
	f.capture("live", listNow.Add(-time.Hour), nil)
	wantUnread(t, f.poll(""), f.refused(reasonMarkerUnread))
}

// A stored id that no document can have must not refuse the row or the page it is on, for good:
// the row is checked by its document id alone.
func TestUnaddressableStoredIDIsCheckedByDocumentID(t *testing.T) {
	t.Parallel()
	for name, stored := range map[string]string{
		"slash": "a/b", "empty": "", "dot": ".", "dots": "..", "reserved": "__x__", "long": strings.Repeat("x", 1501),
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.capture("marked", listNow.Add(-time.Minute), map[string]any{"id": stored})
		f.capture("odd", listNow.Add(-2*time.Minute), map[string]any{"id": stored, "has_photos": false})
		f.capture("live", listNow.Add(-time.Hour), nil)
		f.mark("marked")
		res := f.poll("statuses=in_progress&offset=0&limit=50")
		if rows := strings.Count(res.Body.String(), `"status":"in_progress"`); res.Code != http.StatusOK || rows != 2 {
			t.Errorf("%s: list %d with %d rows, want the two unmarked: %.300s", name, res.Code, rows, res.Body)
		}
		if res = f.detail("odd", poll); res.Code != http.StatusOK {
			t.Errorf("%s: detail %d %.300s", name, res.Code, res.Body)
		}
		if res = f.detail("marked", poll); res.Code != http.StatusNotFound {
			t.Errorf("%s: marked detail %d %.300s", name, res.Code, res.Body)
		}
	}
}

// A client that left during the marker read is not counted as a refusal: the rollout gate reads
// that counter.
func TestCancelledMarkerReadIsNotARefusal(t *testing.T) {
	t.Parallel()
	for cause, refused := range map[error]bool{context.Canceled: false, context.DeadlineExceeded: true, docstore.ErrPath: true} {
		err := classify(fmt.Errorf("%w: %w", readmodel.ErrMarkerUnread, cause))
		var r refusal
		if errors.As(err, &r) != refused || !refused && !errors.Is(err, cause) {
			t.Errorf("%v: %v", cause, err)
		}
	}
}

// The added cost: one marker with the detail's own batch, one batch for a page however long, and
// nothing for the usual poll, which finds no capture.
func TestMarkerReads(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	metered, reads := meteredStore(t, f.bench)
	f.store.docs = metered
	want := func(name string, rows, markers int) {
		t.Helper()
		if *reads != (readTally{rows, markers}) {
			t.Errorf("%s: read %+v, want %d rows and %d markers", name, *reads, rows, markers)
		}
		*reads = readTally{}
	}
	f.poll("")
	want("empty poll", 1, 0) // a query that finds nothing is billed as one read
	f.capture("live", listNow.Add(-time.Hour), map[string]any{"has_photos": false})
	f.poll("")
	want("poll", 1, 1)
	f.detail("live", poll)
	want("detail", 2, 1) // the row and the account deletion fence
}
