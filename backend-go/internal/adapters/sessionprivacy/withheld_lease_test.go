package sessionprivacy

import (
	"context"
	"errors"
	"testing"
	"time"
)

func withheldFixture(t *testing.T) Store {
	t.Helper()
	s := openTestStore(t)
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_owner_privacy
 (uid,revision,generation,memo_token,refused,deleting,withheld_text,withheld_since,withheld_retry_at)
 VALUES ('owner',now(),1,'memo',true,false,'[1]',now(),now())`); err != nil {
		t.Fatal(err)
	}
	return s
}

func TestWithheldGateReleasesConnection(t *testing.T) {
	s := withheldFixture(t)
	called := false
	_, err := s.purgeWithheldText(t.Context(), Eraser{Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
		called = true
		for range 10 {
			time.Sleep(time.Second)
			if n := s.pool.Stat().AcquiredConns(); n != 0 {
				t.Errorf("gate holds %d pool connections", n)
			}
		}
		return false, nil, context.DeadlineExceeded
	}})
	if !errors.Is(err, context.DeadlineExceeded) || !called {
		t.Fatalf("gate called %v, want timeout, got %v", called, err)
	}
}

func TestWithheldLeaseInterleavings(t *testing.T) {
	ctx := t.Context()
	s := withheldFixture(t)
	change := func(sql string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	check := func(want string) {
		t.Helper()
		var got string
		if err := s.pool.QueryRow(ctx, "SELECT COALESCE(withheld_text::text,'') FROM session_owner_privacy").Scan(&got); err != nil || got != want {
			t.Fatalf("text %q, want %q: %v", got, want, err)
		}
	}
	called := false
	_, err := s.purgeWithheldText(ctx, Eraser{Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
		called = true
		change(`UPDATE session_owner_privacy SET withheld_text=withheld_text||'[2]'::jsonb`)
		return false, func(context.Context) error { return nil }, nil
	}})
	if err != nil || !called {
		t.Fatalf("gate %v: %v", called, err)
	}
	check("[1, 2]")

	// Leave a successful gate claim without a commit and let another pass take it over.
	claim := func() []any {
		t.Helper()
		change("UPDATE session_owner_privacy SET withheld_retry_at=now()")
		var uid, version string
		var until time.Time
		if e := s.pool.QueryRow(ctx, claimTextSQL).Scan(&uid, &until, &version); e != nil {
			t.Fatal(e)
		}
		return []any{uid, until, version}
	}
	finish := func(args []any, want int64) {
		t.Helper()
		if tag, e := s.pool.Exec(ctx, clearTextSQL, args...); e != nil || tag.RowsAffected() != want {
			t.Fatalf("commit %v: %v", tag, e)
		}
	}
	old := claim()
	gate := Eraser{Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
		return false, func(context.Context) error { return nil }, nil
	}}
	workCtx, work := gate.slice(ctx)
	if err := work.permit(workCtx, "owner"); err != nil {
		t.Fatal(err)
	}
	work.cancel()
	check("[1, 2]")
	if found, e := s.purgeWithheldText(ctx, gate); found || e != nil {
		t.Fatalf("claimed twice: %v %v", found, e)
	}
	current := claim()
	finish(old, 0)
	check("[1, 2]")
	finish(current, 1)
	change(`UPDATE session_owner_privacy SET withheld_text='[3]',withheld_since=now(),withheld_retry_at=now()`)
	finish(current, 0)
	check("[3]")
}
