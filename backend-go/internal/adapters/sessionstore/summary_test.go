package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type summaryResult struct {
	disposition session.SummaryDisposition
	err         error
}

func (r summaryResult) EnqueueSession(context.Context, queue.Admitting, session.Session, time.Time) (session.SummaryDisposition, error) {
	return r.disposition, r.err
}

func TestSummaryDispositionGatesEpochSeal(t *testing.T) {
	s, q := testStore(t)
	for _, tc := range []struct {
		name     string
		result   summaryResult
		terminal bool
	}{
		{"accepted", summaryResult{session.SummaryAccepted, nil}, true},
		{"already", summaryResult{session.SummaryAlreadyAccepted, nil}, true},
		{"policy", summaryResult{session.SummaryPolicyTerminal, nil}, true},
		{"deferred", summaryResult{session.SummaryDeferred, nil}, false},
		{"unconfigured", summaryResult{session.SummaryUnconfigured, nil}, false},
		{"unknown", summaryResult{255, nil}, false},
		{"error", summaryResult{session.SummaryAccepted, session.ErrInvalid}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			uid := tc.name
			if _, err := s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1)", uid); err != nil {
				t.Fatal(err)
			}
			if _, err := s.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
                VALUES ($1,'sid','cid',1,2,1,1)`, uid); err != nil {
				t.Fatal(err)
			}
			now := time.Now().Add(time.Hour)
			check := func(result summaryResult, terminal bool) {
				t.Helper()
				err := q.Tenant(ctx, uid, func(sc *queue.Scope) error { return s.Summarize(ctx, sc.Admitting(), "sid", now, result) })
				if !errors.Is(err, result.err) {
					t.Fatalf("summarize: %v", err)
				}
				var marked bool
				if err = s.pool.QueryRow(ctx, "SELECT summary_at IS NOT NULL FROM sessions WHERE uid=$1", uid).Scan(&marked); err != nil {
					t.Fatal(err)
				}
				drained, err := s.SealEpoch(ctx, uid, 1)
				if err != nil || drained != terminal || marked != terminal {
					t.Fatalf("marked=%t drained=%t want=%t err=%v", marked, drained, terminal, err)
				}
			}
			check(tc.result, tc.terminal)
			if !tc.terminal {
				check(summaryResult{session.SummaryAccepted, nil}, true)
			}
		})
	}
}
