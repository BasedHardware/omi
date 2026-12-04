package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchledger"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type reuseFunding struct{ calls int }

func (f *reuseFunding) Funding(_ context.Context, a queue.Admitting, _ batch.Authority) (rules.AdmissionInput, error) {
	f.calls++
	return rules.AdmissionInput{}, a.Err()
}

type reuseFixture struct {
	admission batch.Admission
	store     *batchstore.Store
	queue     *queue.Store
	pool      *pgxpool.Pool
	docs      docstoretest.Bench
	owner     batch.Owner
	funding   *reuseFunding
}

func reuseMust(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func reuseDigest(value string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(value))) }

func newReuseFixture(t *testing.T) reuseFixture {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), append(batch.Declarations(), batch.AdmissionRecoveryDeclaration())...)
	pool, err := pgxpool.New(t.Context(), h.URL)
	reuseMust(t, err)
	t.Cleanup(pool.Close)
	store := batchstore.New(pool, h.Store)
	reuseMust(t, store.Migrate(t.Context()))
	docs := docstoretest.Open(t)
	funding := &reuseFunding{}
	ledger, err := batchledger.New(docs.Store, clock.System{}, nil, batchledger.Config{
		OwnerCollection: "owners", ContentCollection: "content", AdmissionPolicy: funding,
	})
	reuseMust(t, err)
	owner := batch.Owner{ID: "synthetic-reuse", Epoch: 5}
	fields := map[string]map[string]any{
		"owners/" + reuseDigest(owner.ID): {"batch_engine": "go", "batch_engine_epoch": 5},
		"batch_pipeline_privacy/" + reuseDigest(owner.ID): {
			"generation": 7, "blocked": false, "purging": false, "memo_token": "0123456789abcdef0123456789abcdef", "memo_schema": 1,
		},
		"batch_pipeline_privacy_global/epoch": {"frozen": false, "seq": 1, "value": "0123456789abcdef"},
	}
	for path, data := range fields {
		_, err := docs.Raw.Doc(path).Set(t.Context(), data)
		reuseMust(t, err)
	}
	reuseMust(t, h.Store.Tenant(t.Context(), owner.ID, func(sc *queue.Scope) error {
		return store.SeedOwner(t.Context(), sc.Admitting(), owner, rules.Head{})
	}))
	objects := &reuseObjects{store: store, pool: pool}
	return reuseFixture{
		store: store, queue: h.Store, pool: pool, docs: docs, owner: owner, funding: funding,
		admission: batch.Admission{Queue: h.Store, Prepare: store, Intake: store, Facts: store, Clock: store,
			Ledger: ledger, IngressLedger: ledger, Coalescing: store, CoalescingPolicy: batch.CoalescingPolicy{Enabled: true},
			SourceLookup: store, SourceObjects: objects},
	}
}

type reuseProducer struct {
	in                     batch.DecodedAdmission
	pack                   batch.CoalescingOffer
	packs, decodes, probes int
	offerAt                time.Time
	store                  *batchstore.Store
}

func (p *reuseProducer) Pack(_ context.Context, a queue.Admitting, offered time.Time) (batch.CoalescingOffer, error) {
	p.packs++
	p.offerAt = offered
	return p.pack, a.Err()
}

func (p *reuseProducer) Decode(ctx context.Context, a queue.Admitting) (batch.DecodedAdmission, error) {
	p.decodes++
	for _, u := range p.in.Upload.Units {
		if p.in.SourceKeys[u.Key.SegmentID] != "" {
			if err := p.store.ReserveSourceStage(ctx, a, u, u.Audio, "input"); err != nil {
				return batch.DecodedAdmission{}, err
			}
		}
	}
	return p.in, a.Err()
}

func (p *reuseProducer) Probe(_ context.Context, a queue.Admitting, unit batch.Unit) (batch.Unit, error) {
	p.probes++
	return unit, a.Err()
}

func (f reuseFixture) ingress(name, target string, capture float64) (batch.AdmissionIngress, *reuseProducer) {
	content, segment := reuseDigest("content-"+name), reuseDigest("segment-"+name)
	authority := batch.Authority{Owner: f.owner, PrivacyGeneration: 7, ContentID: content, UploadID: "bp_go_" + name}
	if target != "" {
		authority.ConversationIDs = []string{target}
	}
	audio := batch.ObjectRef{URI: "gs://fixture/input-" + name, Generation: 2}
	u := batch.Unit{Key: batch.UnitKey{OwnerID: f.owner.ID, Epoch: f.owner.Epoch, SegmentID: segment},
		UploadID: authority.UploadID, Format: batch.Format, PrivacyGeneration: 7, TargetConversationID: target,
		Position: rules.Position{SegmentID: segment, CaptureAt: capture}, Priority: rules.Fresh, DurationSeconds: 1,
		Audio: audio, Route: rules.Parakeet, Funding: rules.Platform, RequiresAdmission: true,
		CustodyDeadline: time.Unix(4_000_000_000, 0)}
	p := &reuseProducer{store: f.store, in: batch.DecodedAdmission{Upload: batch.Upload{
		OwnerID: f.owner.ID, Epoch: f.owner.Epoch, PrivacyGeneration: 7, UploadID: authority.UploadID, ContentID: content,
		ConversationID: target, Lane: rules.FreshLane, Archive: []batch.ObjectRef{audio}, TotalFiles: 1, Units: []batch.Unit{u},
	}}}
	return batch.AdmissionIngress{Authority: authority, Producer: p}, p
}

func (f reuseFixture) hold(t *testing.T, name, target string, capture float64) (batch.AdmissionIngress, *reuseProducer) {
	t.Helper()
	in, p := f.ingress(name, target, capture)
	in.Eligibility = rules.CoalesceEligibility{Target: target, Language: "en", InputLanguage: "en",
		Device: "device", Session: "session", SupportedLanguage: true}
	source, err := batch.CoalescingSourceID(in.ContentID)
	reuseMust(t, err)
	p.pack = batch.CoalescingOffer{CompatibilityKey: reuseDigest(target), Member: batch.CoalescingMember{
		SourceID: source, Raw: batch.ObjectRef{URI: "gs://fixture/pack-" + name, Generation: 3},
		Packing: rules.CoalescePacking{RawBytes: 10, EncodedBytes: 20, FilenameDigests: []string{reuseDigest(name)},
			Start: capture, End: capture + 1, Seconds: 1, SourceFrames: 50, OriginalUnits: 1},
		Lane: rules.FreshLane, Priority: rules.Fresh, Language: "en", Entitlement: "free",
		PolicyID: reuseDigest("policy"), FrozenPolicy: []byte(`{"profile":"fixture"}`),
	}}
	return in, p
}

func (f reuseFixture) healthyScan(t *testing.T) {
	t.Helper()
	var now time.Time
	reuseMust(t, f.pool.QueryRow(t.Context(), "SELECT clock_timestamp()").Scan(&now))
	reuseMust(t, f.store.RecordCoalescingScan(t.Context(), now, time.Time{}))
}

func checkIngress(t *testing.T, s batch.Admission, in batch.AdmissionIngress, disp rules.AdmissionDisposition, retry time.Duration) {
	t.Helper()
	got, err := s.AdmitIngress(t.Context(), in)
	reuseMust(t, err)
	if got.Disposition != disp || got.RetryAfter != retry ||
		(disp == rules.Accepted || disp == rules.CacheHit) && got.UploadID != in.UploadID {
		t.Fatalf("ingress: got %v/%v/%v, want %v/%v/%v", got.Disposition, got.RetryAfter, got.UploadID, disp, retry, in.UploadID)
	}
}

func TestBatchCoalescingThroughAdmissionAndDrain(t *testing.T) {
	t.Parallel()
	f := newReuseFixture(t)
	bypass, unset := f.hold(t, "bypass", "other", 20)
	checkIngress(t, f.admission, bypass, rules.Accepted, 0)
	if unset.decodes != 1 {
		t.Fatal("missing scanner readiness did not bypass to decode")
	}
	f.healthyScan(t)
	first, one := f.hold(t, "one", "target", 40)
	second, two := f.hold(t, "two", "target", 45)
	checkIngress(t, f.admission, first, rules.Accepted, 0)
	checkIngress(t, f.admission, second, rules.Accepted, 0)
	checkIngress(t, f.admission, first, rules.CacheHit, 0)
	overlap, three := f.hold(t, "three", "target", 40)
	checkIngress(t, f.admission, overlap, rules.Retry503, time.Second)
	checkIngress(t, f.admission, overlap, rules.Retry503, time.Second)
	if one.decodes+two.decodes+three.decodes != 0 || one.packs != 1 || two.packs != 1 || one.offerAt.IsZero() {
		t.Fatal("the hold/replay/retry path decoded audio or repacked a winner")
	}
	due, err := f.store.DueCoalescing(t.Context(), time.Now(), true, batchstore.CoalescingDue{}, 10)
	reuseMust(t, err)
	if len(due) != 1 {
		t.Fatalf("due=%d, want one joined group", len(due))
	}
	f.checkDrain(t, due[0], true)
}

func (f reuseFixture) checkDrain(t *testing.T, address batchstore.CoalescingDue, enabled bool) {
	t.Helper()
	ctx := t.Context()
	a := queue.AdmittingForTest(t, f.owner.ID)
	drain, found, err := f.store.ClaimCoalescing(ctx, a, f.owner, address.GroupID, enabled)
	reuseMust(t, err)
	if !found {
		t.Fatal("due group was not sealed")
	}
	batches, err := drain.Batches()
	reuseMust(t, err)
	for i, b := range batches {
		input, producer := f.ingress(fmt.Sprintf("drain-%d", i), "target", 40)
		input.UploadID, input.ContentID = b.JobID, b.ContentID
		producer.in.Upload.UploadID, producer.in.Upload.ContentID = b.JobID, b.ContentID
		producer.in.Upload.Units[0].UploadID = b.JobID
		stale := drain
		stale.Token = "stale"
		input.Drain = &stale
		if got, err := f.admission.AdmitIngress(ctx, input); !errors.Is(err, batch.ErrCoalescingCustody) || got.Disposition != rules.Retry503 {
			t.Fatalf("stale drain accepted: %v %v", got.Disposition, err)
		}
		input.Drain = &drain
		checkIngress(t, f.admission, input, rules.Accepted, 0)
	}
	reuseMust(t, f.admission.FinishDrain(ctx, drain))
	if drain.Mode == rules.CoalesceMerged {
		for _, member := range drain.Members {
			row, err := f.docs.Raw.Doc("users/" + f.owner.ID + "/content/" + member.ContentID).Get(ctx)
			reuseMust(t, err)
			forward, err := row.DataAt("batch_go.coalesced_content_id")
			reuseMust(t, err)
			if forward != batches[0].ContentID {
				t.Fatal("original ledger receipt did not forward to the merged target")
			}
		}
	}
}

func TestBatchCoalescingOffConvertsExactOriginal(t *testing.T) {
	t.Parallel()
	f := newReuseFixture(t)
	f.healthyScan(t)
	in, _ := f.hold(t, "original", "target", 12)
	checkIngress(t, f.admission, in, rules.Accepted, 0)
	due, err := f.store.DueCoalescing(t.Context(), time.Now(), false, batchstore.CoalescingDue{}, 10)
	reuseMust(t, err)
	if len(due) != 1 {
		t.Fatalf("due while off=%d, want one", len(due))
	}
	f.checkDrain(t, due[0], false)
	checkIngress(t, f.admission, in, rules.CacheHit, 0)
}
