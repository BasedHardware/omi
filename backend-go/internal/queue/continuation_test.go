package queue

import (
	"errors"
	"testing"
)

func TestDoneThenCompletesAndEnqueues(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("parent", "tenant"))
	r := claim(t, ctx, s)
	child := demo("child", "tenant")
	enqueue(t, ctx, s, child)
	child.Step = "late"
	receipt := []byte(`{"done": true}`)
	apply(t, r, DoneThen("late", receipt, child, demo("new", "tenant")))
	parent, err := s.Get(ctx, "parent")
	if err != nil || parent.State != StateCompleted || parent.Step != "late" || string(parent.Checkpoint) != string(receipt) {
		t.Fatalf("parent = %+v, err = %v", parent, err)
	}
	existing, err := s.Get(ctx, child.Key)
	if err != nil || existing.Step != "start" {
		t.Fatalf("existing successor = %+v, err = %v", existing, err)
	}
	if job, err := s.Get(ctx, "new"); err != nil || job.State != StateReady {
		t.Fatalf("new successor = %+v, err = %v", job, err)
	}
}

func TestDoneThenRollsBackOnSuccessorFailure(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("parent", "tenant"))
	first := leaseExternal(t, ctx, s)
	bad := demo("bad", "tenant")
	bad.Meta = []byte("invalid JSON")
	next := demo("next", "tenant")
	if err := s.SettleExternal(ctx, first.Key, first.Token, DoneThen("late", nil, next, bad)); err == nil {
		t.Fatal("invalid successor was accepted")
	}
	if job, err := s.Get(ctx, first.Key); err != nil || job.State != StateLeased || job.Step != "start" {
		t.Fatalf("parent changed: %+v, err = %v", job, err)
	}
	if _, err := s.Get(ctx, next.Key); !errors.Is(err, ErrAbsent) {
		t.Fatalf("successor survived rollback: %v", err)
	}
	if err := s.SettleExternal(ctx, first.Key, first.Token, DoneThen("late", nil, demo("foreign", "other"))); !errors.Is(err, ErrState) {
		t.Fatalf("cross-tenant successor: %v", err)
	}
	if job, getErr := s.Get(ctx, first.Key); getErr != nil || job.State != StateLeased || job.Step != "start" {
		t.Fatalf("cross-tenant enqueue changed parent: %+v, err = %v", job, getErr)
	}
	if _, getErr := s.Get(ctx, "foreign"); !errors.Is(getErr, ErrAbsent) {
		t.Fatalf("cross-tenant successor survived: %v", getErr)
	}
	due(t, ctx, s, first.Key)
	second := leaseExternal(t, ctx, s)
	if err := s.SettleExternal(ctx, first.Key, first.Token, DoneThen("late", nil, next)); !errors.Is(err, ErrLease) {
		t.Fatalf("stale continuation: %v", err)
	}
	if err := s.SettleExternal(ctx, second.Key, second.Token, DoneThen("late", nil, next)); err != nil {
		t.Fatal(err)
	}
	if job, err := s.Get(ctx, next.Key); err != nil || job.State != StateReady {
		t.Fatalf("external successor = %+v, err = %v", job, err)
	}
}
