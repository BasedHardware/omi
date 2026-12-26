package sessionstore

import (
	"crypto/sha256"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// admitStuck admits n one-second chunks for each owner, one session per chunk.
func admitStuck(t *testing.T, s *Store, owners []string, n int) {
	t.Helper()
	for _, uid := range owners {
		err := s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
			for i := range n {
				start := float64(1000 + 10*i)
				key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
				if _, _, err := s.Admit(t.Context(), sc.Admitting(), session.Chunk{UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + 1,
					State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1}}); err != nil {
					return err
				}
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

// The old query returned an error once 100,000 chunks were outstanding. Pages of two rows
// make the same walk here: more chunks than a page, ties on one instant across a page edge,
// and the same totals as one unbounded pass would give.
func TestCustodyCountsWalkPagesPastTheOldBound(t *testing.T) {
	now := time.Unix(1800000000, 0)
	s, _ := testStore(t)
	s.custody = custodyBounds{rows: 2, limit: 1200}
	owners := []string{"a", "b", "c", "d", "e"}
	admitStuck(t, s, owners, 3)
	// Every chunk shares one received_at: a page can never advance by timestamp alone.
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=$1::timestamptz-interval '25 hours',
		metadata=COALESCE(metadata,'{}'::jsonb)||CASE WHEN uid IN ('a','c','e') THEN '{"paid_until":1900000000}'::jsonb ELSE '{}'::jsonb END`, now); err != nil {
		t.Fatal(err)
	}
	got, err := s.CustodyCounts(t.Context(), now)
	if err != nil || got != (Custody{PaidOverDay: 3, WithoutConversation: 5}) {
		t.Fatalf("custody = %+v, %v; want 3 paid owners and 5 owners without a conversation", got, err)
	}
	// An unpaid-expired plan does not count, and a linked session leaves the second gauge.
	if _, err = s.pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"paid_until":1}' WHERE uid='a'`); err != nil {
		t.Fatal(err)
	}
	if _, err = s.pool.Exec(t.Context(), `UPDATE sessions SET conversation_id='x'||session_id WHERE uid='b'`); err != nil {
		t.Fatal(err)
	}
	if got, err = s.CustodyCounts(t.Context(), now); err != nil || got != (Custody{PaidOverDay: 2, WithoutConversation: 4}) {
		t.Fatalf("after changes = %+v, %v", got, err)
	}
}

func TestCustodyCountsFailLoudlyBeyondTheirPageBound(t *testing.T) {
	now := time.Unix(1800000000, 0)
	s, _ := testStore(t)
	s.custody = custodyBounds{rows: 2, limit: 2}
	admitStuck(t, s, []string{"a", "b"}, 3)
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=$1::timestamptz-(random()*interval '1 hour')-interval '25 hours'`, now); err != nil {
		t.Fatal(err)
	}
	if _, err := s.CustodyCounts(t.Context(), now); !errors.Is(err, ErrCustodyScanBound) {
		t.Fatalf("err = %v; want ErrCustodyScanBound", err)
	}
}

// Each page must be an index range read, so a pass costs pages, not backlog squared.
func TestCustodyPagesUseTheirIndexes(t *testing.T) {
	s, _ := testStore(t)
	admitStuck(t, s, []string{"a", "b", "c", "d"}, 40)
	if _, err := s.pool.Exec(t.Context(), `ANALYZE session_chunks; ANALYZE sessions`); err != nil {
		t.Fatal(err)
	}
	now := time.Unix(1800000000, 0)
	for name, c := range map[string]struct {
		sql, index string
		args       []any
	}{
		"active":   {activeCustodyPage, "session_unprocessed_age", []any{now, time.Time{}, "", "", int64(50)}},
		"unlinked": {unlinkedCustodyPage, "session_unlinked", []any{now, "", int64(50)}},
	} {
		plan := explain(t, s, c.sql, c.args...)
		if !strings.Contains(plan, c.index) {
			t.Errorf("%s page does not read %s:\n%s", name, c.index, plan)
		}
	}
}

func explain(t *testing.T, s *Store, sql string, args ...any) string {
	t.Helper()
	// Force the planner to price a large table: with 160 rows a sequential scan always wins.
	conn, err := s.pool.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	if _, err = conn.Exec(t.Context(), "SET enable_seqscan=off"); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if _, resetErr := conn.Exec(t.Context(), "RESET enable_seqscan"); resetErr != nil {
			t.Error(resetErr)
		}
	}()
	rows, err := conn.Query(t.Context(), "EXPLAIN "+sql, args...)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	var out strings.Builder
	for rows.Next() {
		var line string
		if err := rows.Scan(&line); err != nil {
			t.Fatal(err)
		}
		out.WriteString(line + "\n")
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	return out.String()
}

// A backlog of exactly the bound's worth of pages is read in full: the lookahead row tells the
// walk it is done, so it never asks for a page past the end.
func TestCustodyCountsReadAnExactlyBoundedBacklog(t *testing.T) {
	now := time.Unix(1800000000, 0)
	s, _ := testStore(t)
	s.custody = custodyBounds{rows: 2, limit: 2}
	admitStuck(t, s, []string{"a", "b"}, 2)
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=$1::timestamptz-interval '25 hours'`, now); err != nil {
		t.Fatal(err)
	}
	got, err := s.CustodyCounts(t.Context(), now)
	if err != nil || got.WithoutConversation != 2 {
		t.Fatalf("exactly four chunks in two pages of two = %+v, %v", got, err)
	}
}

// The walk counts an owner once, by any of its sessions, and gives the same owners as reading every
// session: neither an owner's sessions without audio nor owners that do not count may end the walk.
func TestOwnersWithoutConversationMatchAFullRead(t *testing.T) {
	now := time.Unix(1800000000, 0)
	s, _ := testStore(t)
	s.custody = custodyBounds{rows: 2, limit: 1200}
	admitStuck(t, s, []string{"a-last", "b-linked", "c-refused", "d-deleted", "e-new", "f-no-audio", "g-first"}, 3)
	if _, err := s.pool.Exec(t.Context(), `
		UPDATE session_chunks SET received_at=to_timestamp(1800000000)-interval '3 hours',object_uri=NULL,object_generation=NULL;
		UPDATE session_chunks c SET object_uri='gs://test/clip',object_generation=1 WHERE uid<>'f-no-audio' AND session_id=(
			SELECT CASE WHEN c.uid='g-first' THEN min(session_id) ELSE max(session_id) END FROM sessions s WHERE s.uid=c.uid);
		UPDATE session_chunks SET received_at=to_timestamp(1800000000)-interval '1 hour' WHERE uid='e-new';
		UPDATE sessions SET conversation_id=session_id WHERE uid='b-linked';
		UPDATE sessions SET deleted_at=now() WHERE uid='d-deleted';
		INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('c-refused',now(),1,'',true,false)`); err != nil {
		t.Fatal(err)
	}
	var want int64
	if err := s.pool.QueryRow(t.Context(), `SELECT count(DISTINCT s.uid) FROM sessions s JOIN session_chunks c USING (uid,session_id)
		WHERE s.conversation_id IS NULL AND c.object_uri IS NOT NULL AND c.received_at<$1::timestamptz-interval '2 hours'
		AND `+visibleSession, now).Scan(&want); err != nil {
		t.Fatal(err)
	}
	got, err := s.CustodyCounts(t.Context(), now)
	if err != nil || want != 2 || got.WithoutConversation != want {
		t.Fatalf("owners = %d, %v; a full read gives %d and the fixture has 2", got.WithoutConversation, err, want)
	}
}
