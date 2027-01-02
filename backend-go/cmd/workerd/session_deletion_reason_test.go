package main

import (
	"context"
	"errors"
	"net"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorDeletionReasons(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	// Exhaust only the check pool. The queue's erasure guard uses its own connection.
	cfg := f.pool.Config()
	cfg.MaxConns, cfg.MinConns = 1, 0
	pool, openErr := pgxpool.NewWithConfig(t.Context(), cfg)
	if openErr != nil {
		t.Fatal(openErr)
	}
	defer pool.Close()
	s := sessionstore.New(pool, f.gpu.queue)
	reg := prometheus.NewRegistry()
	s.ObserveDeletion = newDeletionMetrics(reg)
	var readErr error
	var wait bool
	s.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
		if pool.Stat().AcquiredConns() != 0 {
			t.Fatal("connection still held during document read")
		}
		if wait {
			<-ctx.Done()
			return false, ctx.Err()
		}
		return false, readErr
	}
	f.tenant(func(a queue.Admitting) error {
		check := func(want error) {
			t.Helper()
			got := s.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.AfterReply)
			if !errors.Is(got, want) || (want != nil && !errors.Is(got, session.ErrPrivacyPending)) {
				t.Fatalf("got %v, want %v", got, want)
			}
		}
		func() {
			conn, err := pool.Acquire(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			defer conn.Release()
			check(context.DeadlineExceeded)
		}()
		if err := checkDeletionSQLDeadline(t, f.pool, s, a); err != nil {
			return err
		}
		wait = true
		check(context.DeadlineExceeded)
		wait = false
		for _, err := range []error{
			context.DeadlineExceeded, errors.New("synthetic document failure"), context.Canceled,
			&docstore.CallError{Code: "Aborted"}, &docstore.CallError{Code: "Unavailable"},
			&docstore.CallError{Code: "PermissionDenied"}, &net.OpError{Op: "read", Err: errors.New("synthetic")},
			docstore.ErrSpanOverlap, nil} {
			readErr = err
			check(err)
		}
		return nil
	})
	if got := audioMeter(t, reg, "omi_session_vendor_deletion_checks_total"); got["unavailable"] != 10 || got["allow"] != 1 || got["span_overlap"] != 1 {
		t.Fatalf("outcomes %v", got)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != "omi_session_vendor_deletion_unavailable_total" {
			continue
		}
		if len(family.GetMetric()) != 30 {
			t.Fatalf("series %d", len(family.GetMetric()))
		}
		for _, m := range family.GetMetric() {
			var want float64
			for _, label := range m.GetLabel() {
				if label.GetName() == "stage" && label.GetValue() == "after" {
					want = 1
				}
			}
			if m.GetCounter().GetValue() != want {
				t.Fatalf("unexpected metric %v", m)
			}
		}
		return
	}
	t.Fatal("missing unavailable counter")
}

func checkDeletionSQLDeadline(t *testing.T, pool *pgxpool.Pool, s *sessionstore.Store, a queue.Admitting) error {
	t.Helper()
	tx, err := pool.Begin(t.Context())
	if err != nil {
		return err
	}
	defer func() {
		if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = tx.Exec(t.Context(), "LOCK TABLE session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		return err
	}
	err = s.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.AfterReply)
	if !errors.Is(err, session.ErrPrivacyPending) || !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("blocked query: %v", err)
	}
	return nil
}

// A definitive refusal on the extra try must not count as a missed read.
func TestVendorDeletionFinalRefusal(t *testing.T) {
	f := twoErrors(t)
	f.retryDue()
	ctx := t.Context()
	leases, err := f.gpu.claimVendor(ctx, session.Modulate)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim %v %v", leases, err)
	}
	s := f.gpu.store
	reg := prometheus.NewRegistry()
	s.ObserveDeletion = newDeletionMetrics(reg)
	s.SecondError = false
	f.tenant(func(a queue.Admitting) error {
		err := s.CheckVendorSend(ctx, a, leases[0].Chunk.Key, sessionstore.BeforeGrant)
		if !errors.Is(err, session.ErrPrivacyPending) || !sessionstore.UnsettledDeletion(err) {
			t.Fatalf("final refusal: %v", err)
		}
		return nil
	})
	if got := audioMeter(t, reg, "omi_session_vendor_deletion_checks_total"); got["send_blocked"] != 1 || got["unavailable"] != 0 {
		t.Fatalf("outcomes %v", got)
	}
}

// An owner retry with no card must still be refused after the deletion read succeeds.
func TestVendorDeletionOwnerRetryWithoutCard(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.exec("UPDATE sessions SET conversation_id=NULL")
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"owner"}'::jsonb`)
	s := f.gpu.store
	reg := prometheus.NewRegistry()
	s.ObserveDeletion = newDeletionMetrics(reg)
	f.tenant(func(a queue.Admitting) error {
		err := s.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.BeforeGrant)
		if !errors.Is(err, session.ErrDeleted) {
			t.Fatalf("unbound owner retry: %v", err)
		}
		return nil
	})
	if got := audioMeter(t, reg, "omi_session_vendor_deletion_checks_total"); got["deleted"] != 1 || got["unavailable"] != 0 {
		t.Fatalf("outcomes %v", got)
	}
}
