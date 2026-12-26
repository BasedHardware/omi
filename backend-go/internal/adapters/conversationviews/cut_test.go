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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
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

// The deadline passes between the card and its recordings, so the whole transcript is in hand and
// nobody knows what was deleted from it: a counted refusal without a word of it. The shell answers
// 504 for a deadline of the request's own; any other failed read is the 503 of wantUnread. The marker
// comes in one batch with the card, in any order: a deadline that cuts the batch itself leaves no card
// to refuse. That answer is right too but not counted, so the test asks again.
func TestDetailCutUnread(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	var ctx expiring
	f.store.docs = openStore(t, f.bench, func(collection, _, _ string, _ int) {
		if collection == "users/deleted_conversations" && ctx.Err() == nil {
			close(ctx.expire)
			time.Sleep(50 * time.Millisecond)
		}
	})
	for range 50 {
		ctx = expiring{t.Context(), make(chan struct{})}
		req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/v1/conversations/card?"+poll, nil)
		req.Header.Set("Authorization", apitest.Bearer(ownerID))
		res := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(res, req)
		if strings.Contains(res.Body.String(), "kept") || strings.Contains(res.Body.String(), "deleted middle") {
			t.Fatalf("served %s", res.Body)
		}
		// The shell answers at the deadline, while the handler may still be on its way to the counter.
		for wait := 0; wait < 50 && f.refusedDetail(reasonDeletionUnread) == 0; wait++ {
			time.Sleep(20 * time.Millisecond)
		}
		counted := f.refusedDetail(reasonDeletionUnread)
		if res.Code != http.StatusGatewayTimeout || counted > 1 {
			t.Fatalf("%d, counted %v", res.Code, counted)
		}
		if counted == 1 {
			return
		}
	}
	t.Error("no deadline passed after the card was read")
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
