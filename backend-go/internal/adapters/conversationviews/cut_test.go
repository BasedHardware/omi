package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The recorded `detail-*-cut-*` cases (TestCorpusDetail) hold the served cards to Python. These
// tests hold what Python cannot show: the refusals, and what the check costs.

// cutCard seeds card "card" with three lines over recording "rec", whose middle was deleted.
func (f listFixture) cutCard() {
	f.t.Helper()
	at := listNow.Add(-time.Hour)
	line := func(id, text string, start, end float64) map[string]any {
		return map[string]any{"id": id, "text": text, "speaker": "SPEAKER_00", "is_user": true, "start": start, "end": end}
	}
	claim := func(start, end time.Duration) map[string]any {
		return map[string]any{"conversation_id": "card", "start": at.Add(start), "end": at.Add(end)}
	}
	f.capture("card", at, map[string]any{
		"status": "completed", "source": "omi", "has_photos": false, "v3_derived": true, "v3_recording_ids": []any{"rec"},
		"starred": true, "folder_id": "work",
		"structured": map[string]any{"title": "Synthetic title", "overview": "Synthetic overview"},
		"transcript_segments": []any{
			line("a", "kept first", 0, 2), line("b", "deleted middle", 2, 5), line("c", "kept last", 5, 7),
		},
	})
	f.capture("rec", at, map[string]any{
		"recording": true, "source": "omi", "claims": []any{claim(0, 2*time.Second), claim(5*time.Second, 7*time.Second)},
		"deleted_spans": []any{map[string]any{"start": at.Add(2 * time.Second), "end": at.Add(5 * time.Second)}},
	})
}

// The title and the overview were written from the whole transcript, so they go with the part.
func TestDetailCutsTheDeletedPart(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	for _, query := range []string{poll, ""} {
		res := f.detail("card", query)
		body := res.Body.String()
		if res.Code != http.StatusOK || !strings.Contains(body, "kept first") || !strings.Contains(body, "kept last") {
			t.Errorf("%q: %d %s", query, res.Code, body)
		}
		for _, gone := range []string{"deleted middle", "Synthetic title", "Synthetic overview"} {
			if strings.Contains(body, gone) {
				t.Errorf("%q serves %q: %s", query, gone, body)
			}
		}
	}
}

// Only Firebase Auth can date this owner, and Go does not ask it: a counted 503, not a 404.
func TestDetailPairingUnknown(t *testing.T) {
	t.Parallel()
	for _, query := range []string{poll, ""} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.capture("card", listNow.Add(-time.Hour), map[string]any{"capture_time_trust": "untrusted"})
		wantUnread(t, f.detail("card", query), f.refusedDetail(reasonPairingUnknown))
	}
}

// expiring is a request context whose deadline passes when expire is closed.
type expiring struct {
	context.Context
	expire chan struct{}
}

func (e expiring) Done() <-chan struct{} { return e.expire }

func (e expiring) Err() error {
	select {
	case <-e.expire:
		return context.DeadlineExceeded
	default:
		return e.Context.Err()
	}
}

// The shell can return a 504 before DetailBody records the refusal.
type expiringDetail struct {
	*Store
	request  expiring
	finished chan struct{}
}

func (d expiringDetail) DetailBody(ctx context.Context, call apix.Call, q conversations.DetailRead) (json.RawMessage, error) {
	defer close(d.finished)
	// Resolve checks blob absence after Get has fetched both the card and its
	// marker. Wait for the request deadline to reach the snapshot before disclosure.
	d.list.blobAbsent = func(row readmodel.Stored) bool {
		close(d.request.expire)
		<-ctx.Done()
		return storedcodec.BlobAbsent(row)
	}
	return d.Store.DetailBody(ctx, call, q)
}

func TestDetailCutUnread(t *testing.T) {
	clk := clock.Fixed{T: listNow}
	f := newListFixture(t, clk, nil)
	f.cutCard()
	ctx := expiring{t.Context(), make(chan struct{})}
	reader := expiringDetail{f.store, ctx, make(chan struct{})}
	kit, err := apitest.Mount(conversations.Unit(reader, clk), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: clk})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/v1/conversations/card?"+poll, nil)
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	res := httptest.NewRecorder()
	kit.Handler().ServeHTTP(res, req)
	if res.Code != http.StatusGatewayTimeout || strings.Contains(res.Body.String(), "kept") || strings.Contains(res.Body.String(), "deleted middle") {
		t.Fatalf("%d: %s", res.Code, res.Body)
	}
	<-reader.finished
	if got := f.refusedDetail(reasonDeletionUnread); got != 1 {
		t.Fatalf("deletion_unread refusals: got %v, want 1", got)
	}
}

// A failed deletion read is a retryable refusal. A client that left is not counted as one.
func TestUnreadCutIsARefusal(t *testing.T) {
	t.Parallel()
	for cause, refused := range map[error]bool{context.Canceled: false, context.DeadlineExceeded: true, docstore.ErrOwnerMismatch: true} {
		err := classify(detailAnswer(fmt.Errorf("%w: %w", disclosure.ErrUnread, cause)))
		var r refusal
		if errors.As(err, &r) != refused || refused && r.reason != reasonDeletionUnread || !refused && !errors.Is(err, cause) {
			t.Errorf("%v: %v", cause, err)
		}
	}
}

// The added cost: the card's recordings and their markers. A card without recordings, which is
// every card outside V3, costs nothing.
func TestCutReads(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("plain", listNow.Add(-time.Hour), map[string]any{"has_photos": false})
	f.cutCard()
	metered, reads := meteredStore(t, f.bench)
	f.store.docs = metered
	for _, c := range []struct {
		id   string
		want readTally
	}{{"plain", readTally{2, 1}}, {"card", readTally{3, 2}}} {
		*reads = readTally{}
		if res := f.detail(c.id, poll); res.Code != http.StatusOK || *reads != c.want {
			t.Errorf("%s: %d, read %+v, want %+v", c.id, res.Code, *reads, c.want)
		}
	}
}

// A legacy recording has no reciprocal claim. Its last line runs beyond the card,
// into a deletion which does not touch the card's nominal time.
func TestDetailHidesLegacyLinePastEnd(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	f.capture("card", at, map[string]any{
		"status": "completed", "source": "omi", "v3_derived": true, "v3_recording_ids": []any{"rec"},
		"transcript_segments": []any{map[string]any{"id": "a", "start": 5., "end": 9., "text": "synthetic", "is_user": true}},
	})
	f.capture("rec", at, map[string]any{
		"recording": true, "source": "omi", "claims": []any{},
		"deleted_spans": []any{map[string]any{"start": at.Add(8 * time.Second), "end": at.Add(9 * time.Second)}},
	})
	for _, q := range []string{"", poll} {
		res := f.detail("card", q)
		if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "synthetic") {
			t.Errorf("query %q status %d, line returned %t", q, res.Code, strings.Contains(res.Body.String(), "synthetic"))
		}
	}
}

// The wire corpus masks server times. Compare the actual Firestore revisions too.
func TestDetailRevisionsAcrossBoundaryAndDeletion(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	at := listNow.Add(-time.Hour)
	revision := func(id string) time.Time {
		t.Helper()
		snap, err := f.bench.Raw.Doc("users/" + ownerID + "/conversations/" + id).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		return snap.UpdateTime.UTC().Truncate(time.Microsecond)
	}
	card := revision("card")
	check := func(boundary, deleted bool, ids string) {
		t.Helper()
		from := at
		if boundary {
			from = at.Add(500 * time.Millisecond)
		}
		rec := map[string]any{
			"recording": true, "source": "omi",
			"claims": []any{map[string]any{"conversation_id": "card", "start": from, "end": at.Add(7 * time.Second)}},
		}
		if deleted {
			rec["deleted_spans"] = []any{map[string]any{"start": at.Add(2 * time.Second), "end": at.Add(5 * time.Second)}}
		}
		f.capture("rec", at, rec)
		want := card
		if deleted {
			want = revision("rec")
		}
		for _, q := range []string{"", poll} {
			res := f.detail("card", q)
			var view struct {
				Updated time.Time `json:"updated_at"`
				Starred bool      `json:"starred"`
				Folder  string    `json:"folder_id"`
				Lines   []struct {
					ID string `json:"id"`
				} `json:"transcript_segments"`
			}
			if err := json.Unmarshal(res.Body.Bytes(), &view); err != nil || res.Code != http.StatusOK {
				t.Fatalf("%q: %d, %v", q, res.Code, err)
			}
			var got string
			for _, line := range view.Lines {
				got += line.ID
			}
			if got != ids || !view.Updated.Equal(want) || !view.Starred || view.Folder != "work" {
				t.Errorf("%q: got %+v, want lines %s, revision %s, starred in work", q, view, ids, want)
			}
		}
	}
	check(true, false, "bc")
	check(false, false, "abc")
	check(false, true, "ac")
	check(true, true, "c")
}
