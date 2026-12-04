package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type reuseObjects struct {
	store  *batchstore.Store
	pool   *pgxpool.Pool
	change bool
}

func (*reuseObjects) CheckCanonicalResult(_ context.Context, a queue.Admitting, _ batch.Unit, ref batch.ObjectRef) error {
	if ref.URI != "gs://fixture/canonical-result" || ref.Generation != 42 {
		return batch.ErrSourceResultMissing
	}
	return a.Err()
}

func (o *reuseObjects) StageSourceAlias(ctx context.Context, a queue.Admitting, u batch.Unit, _ batch.SourceAliasMarker) (batch.ObjectRef, error) {
	ref := batch.ObjectRef{URI: "gs://fixture/staged-marker", Generation: 51}
	if err := o.store.ReserveSourceStage(ctx, a, u, ref, "result"); err != nil {
		return batch.ObjectRef{}, err
	}
	if o.change {
		_, err := o.pool.Exec(ctx, "UPDATE batchreuse_source_primaries SET expires_at=expires_at-interval '1 hour'")
		if err != nil {
			return batch.ObjectRef{}, err
		}
	}
	return ref, nil
}

func (f reuseFixture) canonical(t *testing.T, key string) {
	t.Helper()
	ctx := t.Context()
	in, p := f.ingress("canonical", "", 50)
	u := p.in.Upload.Units[0]
	p.in.SourceKeys = map[string]string{u.Key.SegmentID: key}
	checkIngress(t, f.admission, in, rules.Accepted, 0)
	// Fixture a completed canonical projection; alias admission and claims below
	// use the real queue, preparation and Firestore ledger.
	result := batch.ResultReceipt{Operation: "canonical-worker", Outcome: rules.Success,
		Object: batch.ObjectRef{URI: "gs://fixture/canonical-result", Generation: 42}}
	_, err := f.pool.Exec(ctx, `UPDATE batch_units SET state='committed',result=$2,log_sequence=1,committed_at=clock_timestamp()
        WHERE unit_id=$1`, u.Key.SegmentID, result)
	reuseMust(t, err)
	_, err = f.pool.Exec(ctx, `INSERT INTO batch_artifacts(uid,engine_epoch,unit_id,object_ref,generation,kind,privacy_generation)
        VALUES ($1,$2,$3,$4,$5,'result',$6)`, f.owner.ID, f.owner.Epoch, u.Key.SegmentID, result.Object.URI,
		result.Object.Generation, u.PrivacyGeneration)
	reuseMust(t, err)
	_, err = f.docs.Raw.Doc("users/"+f.owner.ID+"/content/"+in.ContentID).Set(ctx,
		map[string]any{"engine": "go", "engine_epoch": f.owner.Epoch, "privacy_generation": u.PrivacyGeneration,
			"job_id": u.UploadID, "status": "completed", "batch_go": map[string]any{"admission_digest": "canonical-fixture", "accepted_at": time.Now()}})
	reuseMust(t, err)
	reuseMust(t, f.store.PublishSourcePrimary(ctx, queue.GuardedForTest(t, f.owner.ID, "project"),
		batchstore.SourcePrimaryReceipt{Primary: rules.SourcePrimary{Unit: u.Key, SourceKey: key, PrivacyGeneration: u.PrivacyGeneration,
			Complete: true, ExpiresAt: time.Now().Add(24 * time.Hour), ConversationIDs: []string{"canonical-dependency"}},
			Projection: rules.SourceProjection{Ready: true}}))
	gpu, err := f.queue.LeaseExternal(ctx, []string{string(batch.KindComputeFresh)}, 1)
	reuseMust(t, err)
	if len(gpu) != 1 {
		t.Fatalf("canonical GPU claim=%d", len(gpu))
	}
	reuseMust(t, f.queue.SettleExternal(ctx, gpu[0].Key, gpu[0].Token, queue.Done()))
}

func TestBatchSourceAliasPreparesOnlyOrderedCommit(t *testing.T) {
	t.Parallel()
	f := newReuseFixture(t)
	key := reuseDigest("audio-source")
	f.canonical(t, key)
	in, p := f.ingress("alias", "", 50)
	p.in.Upload.Units[0].Route, p.in.Upload.Units[0].Recognizer = rules.Provider, "fixture"
	p.in.SourceKeys = map[string]string{p.in.Upload.Units[0].Key.SegmentID: key}
	fundingBefore := f.funding.calls
	checkIngress(t, f.admission, in, rules.Accepted, 0)
	if p.probes != 0 || f.funding.calls != fundingBefore {
		t.Fatal("alias reached language probe or funding")
	}
	claims, err := f.queue.LeaseExternal(t.Context(), []string{string(batch.KindCommit)}, 2)
	reuseMust(t, err)
	if len(claims) != 1 || claims[0].Subject != p.in.Upload.Units[0].Key.SegmentID {
		t.Fatalf("commit claims=%v, want exactly the alias", claims)
	}
	paid, err := f.queue.LeaseExternal(t.Context(),
		[]string{string(batch.KindProvider), string(batch.KindComputeFresh), string(batch.KindComputeRecent), string(batch.KindComputeDeep)}, 2)
	reuseMust(t, err)
	if len(paid) != 0 {
		t.Fatalf("paid claims=%v", paid)
	}

	f.healthyScan(t)
	hold, hp := f.hold(t, "erase-held", "target", 20)
	checkIngress(t, f.admission, hold, rules.Accepted, 0)
	scope := batch.EraseScope{Owner: batch.Owner{ID: f.owner.ID}, Kind: batch.EraseAccount}
	eraser := f.store.WithReuseErasure(nil)
	a := queue.AdmittingForTest(t, f.owner.ID)
	page, err := eraser.Inventory(t.Context(), a, scope, "1", 1)
	reuseMust(t, err)
	if len(page.Artifacts) != 1 || page.Artifacts[0].Object != hp.pack.Member.Raw || page.Next == "" {
		t.Fatalf("pre-unit custody missing from erasure inventory: %v", page)
	}
	end, err := eraser.Inventory(t.Context(), a, scope, page.Next, 1)
	reuseMust(t, err)
	if len(end.Artifacts) != 0 || end.Next != "" {
		t.Fatalf("erasure page did not advance: %v", end)
	}
	reuseMust(t, f.queue.Erase(t.Context(), f.owner.ID, func() error { return nil }))
	var remaining int
	reuseMust(t, f.pool.QueryRow(t.Context(), `SELECT (SELECT count(*) FROM batchreuse_coalesce_members) +
        (SELECT count(*) FROM batchreuse_source_primaries) + (SELECT count(*) FROM batchreuse_source_aliases) +
        (SELECT count(*) FROM batchreuse_source_keys) + (SELECT count(*) FROM batchreuse_source_stages) +
        (SELECT count(*) FROM batchreuse_coalesce_groups) + (SELECT count(*) FROM batchreuse_coalesce_heads)`).Scan(&remaining))
	if remaining != 0 {
		t.Fatalf("tenant cascade left %d reuse rows", remaining)
	}
}

func TestBatchSourceAliasProofChangeRetriesBeforePreparing(t *testing.T) {
	t.Parallel()
	f := newReuseFixture(t)
	key := reuseDigest("audio-source")
	f.canonical(t, key)
	f.admission.SourceObjects = &reuseObjects{store: f.store, pool: f.pool, change: true}
	in, p := f.ingress("invalidated-alias", "", 50)
	p.in.SourceKeys = map[string]string{p.in.Upload.Units[0].Key.SegmentID: key}
	got, err := f.admission.AdmitIngress(t.Context(), in)
	if !errors.Is(err, batch.ErrSourceAliasChanged) || got.Disposition != rules.Retry503 || p.probes != 0 {
		t.Fatalf("changed proof: decision=%v, err=%v, probes=%d", got.Disposition, err, p.probes)
	}
	var n int
	reuseMust(t, f.pool.QueryRow(t.Context(), "SELECT count(*) FROM batch_uploads WHERE content_id=$1", in.ContentID).Scan(&n))
	if n != 0 {
		t.Fatal("a changed alias proof left a prepared sibling set")
	}
}
