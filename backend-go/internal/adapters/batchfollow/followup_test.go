package batchfollow

import (
	"context"
	"errors"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/objectlake"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const (
	owner      = "test-owner"
	stagedURI  = "gs://stage/wav"
	primary    = "primary"
	survivor   = "survivor"
	sourceCID  = "source"
	ledgerPath = "users/" + owner + "/sync_content_ledger/content"
)

type audioMemory struct {
	mu           sync.Mutex
	stageHook    func() error
	manifestHook func() error
	ranges       []AudioRange
	copies       []batch.ObjectRef
	manifests    []string
	missing      string
}

func (a *audioMemory) Stage(_ context.Context, g queue.Guarded, plan AudioPlan) ([]batch.ObjectRef, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if err := g.Err(); err != nil {
		return nil, err
	}
	a.ranges = slices.Clone(plan.Ranges)
	if a.stageHook != nil {
		if err := a.stageHook(); err != nil {
			return nil, err
		}
	}
	return []batch.ObjectRef{{URI: "gs://playback/" + plan.Target, Generation: 41}}, nil
}

func (a *audioMemory) Copy(_ context.Context, g queue.Guarded, ref batch.ObjectRef, target string) (batch.ObjectRef, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.copies = append(a.copies, ref)
	return batch.ObjectRef{URI: "gs://playback/" + target, Generation: 42}, g.Err()
}

func (a *audioMemory) Current(_ context.Context, g queue.Guarded, ref batch.ObjectRef) error {
	if ref.URI == a.missing {
		return objectlake.ErrAbsent
	}
	return g.Err()
}

func (a *audioMemory) Manifest(_ context.Context, g queue.Guarded, target string) ([]document, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.manifests = append(a.manifests, target)
	if a.manifestHook != nil {
		if err := a.manifestHook(); err != nil {
			return nil, err
		}
	}
	return []document{{"id": "file", "conversation_id": target}}, g.Err()
}

type deliveries struct {
	mu        sync.Mutex
	calls     []EnrichmentTask
	names     map[string]bool
	loseFirst bool
}

func (d *deliveries) WakeEnrichment(_ context.Context, g queue.Guarded, task EnrichmentTask) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, task)
	d.names[task.Name] = true
	if d.loseFirst && len(d.calls) == 1 {
		return errors.New("lost wake reply")
	}
	return g.Err()
}

func (*deliveries) WakeV3(_ context.Context, g queue.Guarded, _, _ string) error {
	return g.Err()
}

type indexMemory struct{}

func (indexMemory) InvalidatePeople(_ context.Context, g queue.Guarded, _, _ string) error {
	return g.Err()
}

func (indexMemory) ConvergeSearch(_ context.Context, g queue.Guarded, _, _, _ string) error {
	return g.Err()
}

type partSource struct {
	part       batch.FollowupPart
	finished   chan struct{}
	suppressed atomic.Bool
	once       sync.Once
}

func (p *partSource) LoadFollowup(_ context.Context, g queue.Guarded, _ batch.UnitKey, _ int) (batch.FollowupPart, error) {
	return p.part, g.Err()
}

func (p *partSource) SuppressFollowup(_ context.Context, g queue.Guarded, _ batch.UnitKey, _ int) error {
	p.suppressed.Store(true)
	return g.Err()
}

func (p *partSource) FinishFollowup(_ context.Context, g queue.Guarded, _ batch.UnitKey) ([]queue.NewJob, error) {
	p.once.Do(func() { close(p.finished) })
	return nil, g.Err()
}

type lostArm struct {
	Store
	mu    sync.Mutex
	calls int
}

func (a *lostArm) Arm(ctx context.Context, g queue.Guarded, part batch.FollowupPart, op string) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	if err := a.Store.Arm(ctx, g, part, op); err != nil {
		return err
	}
	a.calls++
	if a.calls == 1 {
		return errors.New("lost arm reply after commit")
	}
	return nil
}

type rig struct {
	docstoretest.Bench
	adapter Store
	audio   *audioMemory
	tasks   *deliveries
	source  *partSource
}

func fixture(t *testing.T) rig {
	t.Helper()
	b := docstoretest.Open(t)
	now := time.Unix(2_000, 0).UTC()
	r := rig{
		Bench: b, audio: &audioMemory{}, tasks: &deliveries{names: make(map[string]bool)},
		source: &partSource{finished: make(chan struct{})},
	}
	r.source.part = batch.FollowupPart{
		ID: batch.EffectID{Authority: batch.Authority{
			Owner: batch.Owner{ID: owner, Epoch: 2}, UploadID: "upload", ContentID: "content", PrivacyGeneration: 4,
		}, SegmentID: "segment", PartID: "part"},
		Outputs: []string{primary}, SourceConversationIDs: []string{sourceCID},
		Audio: batch.ObjectRef{URI: stagedURI, Generation: 3}, CaptureAt: 1_000, Duration: 8, PartStart: 1_000, PartEnd: 1_008,
		IncomingSegments: 2, Protection: "standard", Language: "en", Backfill: true,
		Playback: true, PublishAudioFiles: true, Enrichment: true,
	}
	dispatch := Dispatch{"backfill", "https://example.invalid/v2/sync-jobs/run", "https://example.invalid/v2/sync-jobs/run", "invoker@example.invalid"}
	r.adapter = Store{
		Docs: b.Store, OwnersCollection: "batch_pipeline_test_owners", LedgerCollection: "sync_content_ledger",
		Clock: clock.Fixed{T: now}, Audio: r.audio, Index: indexMemory{}, Tasks: r.tasks,
		Policy: EnrichmentPolicy{Backfill: dispatch, BackfillRouting: true, Settle: time.Minute, FirstSummaryDeadline: time.Hour},
	}
	r.put(t, "users/"+owner, document{"data_protection_level": "standard", "private_cloud_sync_enabled": true})
	r.put(t, r.adapter.OwnersCollection+"/"+digest(owner), document{"batch_engine": "go", "batch_engine_epoch": 2})
	r.put(t, "batch_pipeline_privacy_global/epoch", document{"value": "emulator-epoch-0001", "seq": 1, "frozen": false})
	r.put(t, "batch_pipeline_privacy/"+digest(owner), document{
		"generation": 4, "memo_schema": 1, "memo_token": "00112233445566778899aabbccddeeff", "blocked": false, "purging": false,
	})
	r.putLedger(t, document{})
	r.put(t, conversationPath(sourceCID), document{"status": "completed"})
	r.put(t, conversationPath(primary), recordedRow())
	return r
}

func recordedRow() document {
	return document{
		"started_at": time.Unix(1_000, 0).UTC(), "status": "completed", "private_cloud_sync_enabled": true,
		"transcript_segments": []document{
			{"start": 2.0, "end": 3.5, "speaker_id_scope": "sync:segment", "text": "surviving line"},
			{"start": 4.0, "end": 6.0, "speaker_id_scope": "sync:other", "text": "untouched line"},
		},
	}
}

func conversationPath(cid string) string { return "users/" + owner + "/conversations/" + cid }

func (r rig) put(t *testing.T, path string, row document) {
	t.Helper()
	if _, err := r.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func (r rig) putLedger(t *testing.T, goState document) {
	t.Helper()
	goState["admission_digest"] = "admitted"
	goState["accepted_at"] = time.Unix(1, 0).UTC()
	r.put(t, ledgerPath, document{
		"engine": "go", "engine_epoch": 2, "privacy_generation": 4, "job_id": "upload", "batch_go": goState,
	})
}

func (r rig) read(t *testing.T, path string) document {
	t.Helper()
	doc, err := r.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return doc.Data()
}

func (r rig) run(t *testing.T, enrichment batch.FollowupEnrichment) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), batch.FollowupDeclaration())
	f := batch.Followup{Source: r.source, Assignment: r.adapter, Playback: r.adapter, Enrichment: enrichment}
	h.Start(map[string]queue.Handler{batch.FollowupKind: f})
	first, err := batch.NewFollowupJob(batch.UnitKey{OwnerID: owner, Epoch: 2, SegmentID: "segment"})
	if err != nil {
		t.Fatal(err)
	}
	if err := h.Store.Tenant(t.Context(), owner, func(scope *queue.Scope) error {
		_, _, err := scope.Enqueue(t.Context(), first)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	select {
	case <-r.source.finished:
	case <-time.After(15 * time.Second):
		t.Fatalf("follow-up did not reach completion: %v", h.Reports())
	}
}

func TestLostRepliesArmEnrichmentOnce(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.source.part.Playback = false
	r.tasks.loseFirst = true
	lost := &lostArm{Store: r.adapter}
	r.run(t, lost)
	lost.mu.Lock()
	defer lost.mu.Unlock()
	r.tasks.mu.Lock()
	defer r.tasks.mu.Unlock()
	rowID := digest(owner + "\x00" + primary)
	row := r.read(t, outboxCollection+"/"+rowID)
	ready := lookupReady(r.read(t, ledgerPath), r.source.part.ID)
	if number(row["version"]) != 1 || ready["ready"] != true || lost.calls != 2 {
		t.Fatalf("arm receipt or outbox version changed on replay: receipt %v, row %v, calls %d", ready, row, lost.calls)
	}
	if len(r.tasks.calls) != 2 || len(r.tasks.names) != 1 || r.tasks.calls[0] != r.tasks.calls[1] ||
		r.tasks.calls[0].Dispatch.Queue != "backfill" || r.tasks.calls[0].DueAt.Unix() != 2_060 {
		t.Fatalf("wake did not recover the same backfill task: %v", r.tasks.calls)
	}
}

func TestRedirectRevisitedAfterAudioCopy(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.put(t, conversationPath(survivor), recordedRow())
	r.audio.stageHook = func() error {
		_, err := r.Raw.Doc(conversationPath(primary)).Set(t.Context(), document{"deleted": true, "sync_merged_into": survivor})
		return err
	}
	r.run(t, r.adapter)
	r.audio.mu.Lock()
	defer r.audio.mu.Unlock()
	want := []AudioRange{{Start: 2, End: 3.5, Timestamp: 1_002}}
	if !slices.Equal(r.audio.ranges, want) {
		t.Fatalf("ranges = %v, want %v", r.audio.ranges, want)
	}
	if want := (batch.ObjectRef{URI: "gs://playback/" + primary, Generation: 41}); len(r.audio.copies) != 1 || r.audio.copies[0] != want {
		t.Fatalf("late audio copy lost the donor's exact generation: %v", r.audio.copies)
	}
	if !slices.Equal(r.audio.manifests, []string{survivor}) ||
		r.read(t, conversationPath(primary))["audio_files"] != nil || r.read(t, conversationPath(survivor))["audio_files"] == nil {
		t.Fatal("playback was published to the wrong conversation")
	}
	if r.Exists(t, outboxCollection+"/"+digest(owner+"\x00"+primary)) ||
		!r.Exists(t, outboxCollection+"/"+digest(owner+"\x00"+survivor)) {
		t.Fatal("enrichment did not follow the canonical redirect")
	}
}

func TestSourceDeletedDuringCopySuppressesPublication(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.audio.stageHook = func() error {
		_, err := r.Raw.Doc("users/"+owner+"/deleted_conversations/"+sourceCID).Set(t.Context(), document{"deleted": true})
		return err
	}
	r.run(t, r.adapter)
	assertSuppressed(t, r)
}

func TestSourceDeletedAtManifestWriteSuppressesPublication(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.audio.manifestHook = func() error {
		_, err := r.Raw.Doc(conversationPath(sourceCID)).Delete(t.Context())
		return err
	}
	r.run(t, r.adapter)
	if !r.source.suppressed.Load() || r.read(t, conversationPath(primary))["audio_files"] != nil ||
		r.Exists(t, outboxCollection+"/"+digest(owner+"\x00"+primary)) {
		t.Fatal("source removal during manifest listing did not fence publication")
	}
}

func TestStagedGenerationRemovedBeforePublicationSuppressesPublication(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.audio.missing = stagedURI
	r.run(t, r.adapter)
	assertSuppressed(t, r)
}

func assertSuppressed(t *testing.T, r rig) {
	t.Helper()
	r.audio.mu.Lock()
	defer r.audio.mu.Unlock()
	r.tasks.mu.Lock()
	defer r.tasks.mu.Unlock()
	if !r.source.suppressed.Load() || r.read(t, conversationPath(primary))["audio_files"] != nil || len(r.audio.manifests) != 0 ||
		lookupReady(r.read(t, ledgerPath), r.source.part.ID) != nil ||
		r.Exists(t, outboxCollection+"/"+digest(owner+"\x00"+primary)) || len(r.tasks.calls) != 0 {
		t.Fatal("deleted source produced visible playback or enrichment")
	}
}

type assignmentObserver struct {
	indexMemory
	deliveries
	effects []string
}

func (x *assignmentObserver) WakeV3(_ context.Context, g queue.Guarded, _, _ string) error {
	x.mu.Lock()
	defer x.mu.Unlock()
	x.effects = append(x.effects, "v3")
	return g.Err()
}

func (x *assignmentObserver) InvalidatePeople(_ context.Context, g queue.Guarded, _, _ string) error {
	x.mu.Lock()
	defer x.mu.Unlock()
	x.effects = append(x.effects, "people")
	return g.Err()
}

func (x *assignmentObserver) ConvergeSearch(_ context.Context, g queue.Guarded, _, id, _ string) error {
	x.mu.Lock()
	defer x.mu.Unlock()
	x.effects = append(x.effects, "search:"+id)
	return g.Err()
}

func TestAssignmentEffectsConvergeBeforeEnrichment(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	r.source.part.Playback = false
	external := &assignmentObserver{deliveries: deliveries{names: make(map[string]bool)}}
	r.adapter.Index, r.adapter.Tasks = external, external
	row := recordedRow()
	row["recording"], row["sync_merged_from"] = true, []string{"donor"}
	r.put(t, conversationPath(primary), row)
	r.put(t, conversationPath("donor"), document{"deleted": true, "sync_merged_into": primary})
	quiet := "conversation_finalization_jobs/quiet-" + digest(owner+"\x00"+primary)
	r.put(t, quiet, document{"kind": "listen_quiet_check", "status": "waiting_quiet", "reconcile_after_at": time.Unix(5, 0)})
	r.run(t, r.adapter)
	job := r.read(t, quiet)
	if job["status"] != "quiet_done" || job["reconcile_after_at"] != nil {
		t.Fatalf("quiet check remained indexed: %v", job)
	}
	if got := r.read(t, conversationPath(primary)); got["v3_pending"] != true || got["v3_pending_since"] == nil {
		t.Fatal("v3 wake did not mark the recording pending")
	}
	external.mu.Lock()
	defer external.mu.Unlock()
	if !slices.Equal(external.effects, []string{"people", "search:donor", "search:primary", "v3"}) ||
		len(external.calls) != 1 {
		t.Fatalf("assignment effects = %v, enrichment wakes = %v", external.effects, external.calls)
	}
}

func TestLoadPartRequiresAllAssignmentReceipts(t *testing.T) {
	t.Parallel()
	r := fixture(t)
	start := document{
		"digest": "digest", "part_index": 0, "part_count": 2, "state": "persisted", "incoming_segment_count": 2,
		"outputs": []document{{"conversation_id": primary, "audio_required": true}},
	}
	parts := document{"segment:head": start}
	r.putLedger(t, document{"parts": parts})
	snapshot := batch.ProjectionSnapshot{
		Authority: r.source.part.ID.Authority,
		Unit:      batch.Unit{Key: batch.UnitKey{OwnerID: owner, Epoch: 2, SegmentID: "segment"}},
	}
	g := queue.GuardedForTest(t, owner, "load")
	if _, err := r.adapter.LoadPart(t.Context(), g, snapshot, 0); !errors.Is(err, batch.ErrProjectionInvariant) {
		t.Fatalf("incomplete assignment: %v", err)
	}
	parts["segment:tail"] = document{"digest": "digest", "part_index": 1, "part_count": 2, "state": "ready"}
	r.putLedger(t, document{"parts": parts})
	part, err := r.adapter.LoadPart(t.Context(), g, snapshot, 0)
	if err != nil || !part.More || part.ID.PartID != "head" || part.IncomingSegments != 2 || !part.Playback {
		t.Fatalf("load ordered assignment: %+v, %v", part, err)
	}
}
