package batchstore

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type projectionProbe struct {
	inputs ProjectionInputs
	result chan error
}

func (p projectionProbe) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func (p projectionProbe) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	err := run.Guard(ctx, p.check)
	p.result <- err
	return queue.Done()
}

func (p projectionProbe) check(ctx context.Context, g queue.Guarded) error {
	key := batch.UnitKey{OwnerID: g.Tenant(), Epoch: 1, SegmentID: "segment"}
	s, err := p.inputs.LoadProjection(ctx, g, key)
	if err != nil {
		return err
	}
	if s.Input.Entry.Sequence != 1 || s.Input.Head.ProjectedSequence != 0 ||
		s.Upload.Binding.Language != "en" || s.Input.State != rules.ProjectionPending {
		return errors.New("projection did not recover the committed entry and frozen input")
	}
	m, err := p.inputs.LoadProjectionMaterial(ctx, g, s)
	if err != nil {
		return err
	}
	if len(m.Parts) != 1 || m.Parts[0].Disposition != batch.PartEmpty {
		return errors.New("silence did not produce a stable empty part")
	}
	receipts := []batch.EffectReceipt{{ID: batch.EffectID{
		Authority: s.Authority, PartID: m.Parts[0].ID, SegmentID: key.SegmentID,
	}, Digest: "receipt"}}
	d := rules.ProjectionDecision{State: rules.ProjectionProjected, Advance: true}
	for range 2 {
		if err := p.inputs.SettleProjection(ctx, g, key, 1, receipts, d); err != nil {
			return err
		}
	}
	receipts[0].Digest = "different"
	if err = p.inputs.SettleProjection(ctx, g, key, 1, receipts, d); !errors.Is(err, ErrConflict) {
		return errors.New("projection accepted a different replay")
	}
	for range 2 {
		if err := p.inputs.SuppressFollowup(ctx, g, key, 0); err != nil {
			return err
		}
	}
	completion, err := p.inputs.LoadCompletion(ctx, g, s.Authority.Owner, s.Authority.UploadID, 1)
	if err != nil {
		return err
	}
	if completion.Settlement.Siblings[0].Receipts[0].Disposition != rules.PartSourceDeleted {
		return errors.New("completion lost suppressed assignment disposition")
	}
	return nil
}

func TestProjectionSettlesAndReplaysCommittedEntry(t *testing.T) {
	t.Parallel()
	s, h := newFixture(t)
	ctx := t.Context()
	owner := batch.Owner{ID: "projection", Epoch: 1}
	a := queue.AdmittingForTest(t, owner.ID)
	must(t, s.SeedOwner(ctx, a, owner, rules.Head{}))
	item := unit("segment", 1, rules.ResultReady)
	item.Result = &batch.ResultReceipt{Operation: "silence", Outcome: rules.Silence, Object: batch.ObjectRef{URI: "gs://fixture/silence", Generation: 1}}
	u, d := staged(owner, "upload", 1, item)
	u.Binding.Language = "en"
	_, err := s.PrepareUpload(ctx, a, u, d, queue.NewJob{})
	must(t, err)
	commitJob := stageJob(t, h, d.Units[0], batch.KindCommit)
	must(t, s.Activate(ctx, a, receipt(u, d), []queue.NewJob{commitJob}))
	probe := projectionProbe{inputs: ProjectionInputs{Store: s}, result: make(chan error, 1)}
	h.Start(map[string]queue.Handler{
		string(batch.KindCommit):  batch.CommitHandler{Store: s, Clock: clock.System{}},
		string(batch.KindProject): probe,
	})
	project, err := batch.NewJob(batch.Job{Kind: batch.KindProject, OwnerID: owner.ID, Epoch: 1, SegmentID: "segment", LogSequence: 1})
	must(t, err)
	h.Settled(commitJob.Key)
	h.Settled(project.Key)
	must(t, <-probe.result)
}
