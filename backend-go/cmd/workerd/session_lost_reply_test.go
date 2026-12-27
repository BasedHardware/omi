package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func lostReplies(t *testing.T, f *handoverFixture) (total float64) {
	t.Helper()
	for _, route := range []session.Route{session.Soniox, session.Modulate} {
		var m dto.Metric
		if err := f.gpu.lostReplies.WithLabelValues(string(route)).Write(&m); err != nil {
			t.Fatal(err)
		}
		total += m.GetCounter().GetValue()
	}
	return total
}

func TestAPaidReplyWhoseCheckRunsOutIsCountedOnce(t *testing.T) {
	unread := errors.New("unavailable")
	for name, tc := range map[string]struct {
		route  session.Route
		answer error  // what every check after the reply says
		gone   bool   // the check finds a deletion
		during string // what happens to the row while the vendor works
		cancel bool   // the pass is stopped instead of running out of time
		early  bool   // the check before the send runs out of time
		lost   float64
		state  session.State
		err    error
	}{
		"modulate":            {route: session.Modulate, answer: unread, lost: 1, state: session.Pending},
		"soniox":              {route: session.Soniox, answer: unread, lost: 1, state: session.Pending},
		"deleted":             {route: session.Modulate, gone: true, state: session.Failed},
		"cut in part":         {route: session.Modulate, answer: docstore.ErrSpanOverlap, state: session.Pending},
		"cut of unknown span": {route: session.Modulate, answer: docstore.ErrSpanUnknown, state: session.Pending},
		"blocked":             {route: session.Modulate, answer: docstore.ErrSendBlocked, state: session.Pending},
		"broken merge":        {route: session.Modulate, answer: docstore.ErrPath, state: session.Pending},
		"lost lease":          {route: session.Modulate, answer: unread, during: "UPDATE session_chunks SET reservation='999'", state: session.Reserved, err: session.ErrLease},
		"saved reply":         {route: session.Modulate, answer: unread, during: "UPDATE session_chunks SET result='{}',speech_seconds=1,paid=true", state: session.Reserved, err: session.ErrLease},
		"stopped":             {route: session.Modulate, answer: unread, cancel: true, state: session.Pending},
		"before the send":     {route: session.Modulate, answer: unread, early: true, state: session.Pending},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.gpu.lostReplies = newLostReplies(prometheus.NewRegistry())
			f.admitVendor(tc.route)
			held, err := f.gpu.claimVendor(t.Context(), tc.route)
			if err != nil || len(held) != 1 {
				t.Fatal("claim", err)
			}
			pass, stop := context.WithCancel(t.Context())
			defer stop()
			call, hangUp := context.WithTimeout(pass, 3*time.Second)
			defer hangUp()
			held[0].Until = time.Now().Add(8 * time.Second) // The check after the reply stops five seconds earlier.
			if tc.cancel {
				held[0].Until = time.Now().Add(time.Minute)
			}
			sent, read := false, f.gpu.store.ReadDeletion
			f.gpu.store.ReadDeletion = func(ctx context.Context, live docstore.Live, ids []docstore.DeletionBinding) (bool, error) {
				if !sent && !tc.early {
					return read(ctx, live, ids)
				}
				if tc.cancel {
					stop()
				} else if !errors.Is(tc.answer, unread) || tc.early {
					<-call.Done() // The answer comes as the time runs out.
					time.Sleep(50 * time.Millisecond)
				}
				return tc.gone, tc.answer
			}
			v := &deletingVendor{send: func() {
				sent = true
				if tc.during != "" {
					f.exec(tc.during)
				}
			}}
			if err := f.gpu.executeVendor(t.Context(), pass, call, held[0], v); !errors.Is(err, tc.err) {
				t.Fatalf("pass = %v, want %v", err, tc.err)
			}
			f.want(tc.state, tc.route)
			if got := lostReplies(t, f); got != tc.lost || v.released != (sent && tc.err == nil) {
				t.Fatalf("lost %v, want %v; vendor copy removed = %t", got, tc.lost, v.released)
			}
			if tc.lost == 0 {
				return
			}
			var bare bool
			if err := f.pool.QueryRow(t.Context(), "SELECT paid AND result IS NULL AND NOT metadata ? 'vendor_job' FROM session_chunks").Scan(&bare); err != nil || !bare {
				t.Fatalf("only the paid mark may stay: %t, %v", bare, err)
			}
			f.gpu.store.ReadDeletion = read
			f.exec("UPDATE session_chunks SET ready_at=now()")
			if !f.vendor(tc.route, &countingVendor{words: heardWords()}) {
				t.Fatal("no second send")
			}
			f.want(session.Complete, tc.route)
			if got := lostReplies(t, f); got != tc.lost {
				t.Fatalf("the second send changed the count to %v", got)
			}
		})
	}
}
