package batchstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestScopedEraseRequiresFenceAndExactObjectGeneration(t *testing.T) {
	t.Parallel()
	s, _ := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "scope", Epoch: 3}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	u, d := staged(owner, "scoped", 4,
		unit("remove", 1, rules.Held), unit("keep", 2, rules.Held))
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	must(t, s.Activate(ctx, a, receipt(u, d), nil))
	scope := batch.EraseScope{Owner: owner, Kind: eraseConversation, ConversationID: "remove", PrivacyGeneration: 4}
	if _, err := s.EraseArtifacts(ctx, a, scope, 1); !errors.Is(err, ErrScope) {
		t.Fatalf("unfenced scan: %v", err)
	}
	must(t, s.FenceErase(ctx, a, scope))
	items, err := s.EraseArtifacts(ctx, a, scope, 10)
	must(t, err)
	if len(items) != 2 {
		t.Fatalf("expected input and archive, got %+v", items)
	}
	stale := items[0]
	stale.Object.Generation++
	must(t, s.EraseBatchRows(ctx, a, scope, []batch.Artifact{stale}))
	if countTenant(t, s, "batch_units", owner.ID) != 2 {
		t.Fatal("wrong generation released a unit before deleting its object")
	}
	must(t, s.EraseBatchRows(ctx, a, scope, items))
	must(t, s.EraseBatchRows(ctx, a, scope, items))
	if countTenant(t, s, "batch_units", owner.ID) != 1 {
		t.Fatal("scoped erase did not keep the other sibling")
	}
	retryUpload, retry := staged(owner, "other-upload", 4, unit("remove", 1, rules.Held))
	if _, err := s.PrepareUpload(ctx, a, retryUpload, retry, queue.NewJob{}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("erased conversation admitted again: %v", err)
	}
}

func TestEraseQueueLeavesZeroRowsInEveryBatchTable(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "wipe", Epoch: 3}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	u, d := staged(owner, "upload", 4, unit("part", 1, rules.Held))
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	must(t, s.Activate(ctx, a, receipt(u, d), nil))
	must(t, s.FenceErase(ctx, a, batch.EraseScope{Owner: owner, Kind: eraseConversation,
		ConversationID: "other", PrivacyGeneration: 4}))

	// Populate the two remaining tables without creating vendor work or another tenant.
	_, err = s.pool.Exec(ctx, `INSERT INTO batch_paid_operations(uid,engine_epoch,unit_id,operation,vendor,state)
        VALUES ($1,$2,'part','operation','fixture','reserved')`, owner.ID, owner.Epoch)
	must(t, err)
	_, err = s.pool.Exec(ctx, `INSERT INTO batch_erased_log(uid,engine_epoch,log_sequence,unit_id,previous_unit)
        VALUES ($1,$2,1,'erased','')`, owner.ID, owner.Epoch)
	must(t, err)
	other := batch.Owner{ID: "unrelated", Epoch: 1}
	must(t, s.SeedOwner(ctx, queue.AdmittingForTest(t, other.ID), other, rules.Head{}))
	tables := batchTables(t, s)
	for _, table := range tables {
		if countTenant(t, s, table, owner.ID) == 0 {
			t.Fatalf("fixture failed to populate %s", table)
		}
	}
	must(t, h.Store.EraseQueue(ctx, owner.ID))
	for _, table := range tables {
		if countTenant(t, s, table, owner.ID) != 0 {
			t.Errorf("%s retained a row", table)
		}
	}
	if countTenant(t, s, "batch_owners", other.ID) != 1 {
		t.Fatal("unrelated tenant was erased")
	}
	if err := s.SeedOwner(ctx, a, owner, rules.Head{}); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("erased owner could seed again: %v", err)
	}
}
