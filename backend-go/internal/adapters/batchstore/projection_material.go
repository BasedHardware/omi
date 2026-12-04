package batchstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ProjectionResults decodes authenticated result bytes and frozen manifest
// context. The pinned generation must be checked by the reader.
type ProjectionResults interface {
	ReadProjectionResult(context.Context, queue.Guarded, batch.ProjectionSnapshot) (batch.ProjectionMaterial, rules.TerminalEmptyEvidence, error)
}

// ProjectionInputs joins the durable store with a result reader. Only the
// projection worker receives the transient material.
type ProjectionInputs struct {
	*Store
	Results ProjectionResults
}

// LoadProjectionMaterial classifies the original worker outcome before allowing
// assignment. Silence has a stable empty part even without a result artifact.
func (p ProjectionInputs) LoadProjectionMaterial(ctx context.Context, g queue.Guarded, snapshot batch.ProjectionSnapshot) (batch.ProjectionMaterial, error) {
	if err := g.Err(); err != nil {
		return batch.ProjectionMaterial{}, err
	}
	if err := validOwner(g.Tenant(), snapshot.Authority.Owner); err != nil {
		return batch.ProjectionMaterial{}, err
	}
	unit := snapshot.Unit
	outcome := snapshot.Input.Entry.Result.Outcome
	var material batch.ProjectionMaterial
	var evidence rules.TerminalEmptyEvidence
	if outcome != rules.Silence {
		if p.Results == nil {
			return material, ErrProjectionUnavailable
		}
		var err error
		material, evidence, err = p.Results.ReadProjectionResult(ctx, g, snapshot)
		if err != nil {
			return material, err
		}
	}
	evidence.DurationSeconds = unit.DurationSeconds
	switch decision := rules.ProjectionDisposition(rules.ProjectDispositionInput{
		Outcome: outcome, TerminalEmpty: evidence, Now: snapshot.Input.Now,
	}); decision.Action {
	case rules.ProjectAssign:
		if len(material.Parts) == 0 && material.HoldReason == "" && material.RetryAt.IsZero() {
			return material, batch.ErrProjectionInvariant
		}
		return material, nil
	case rules.ProjectEmpty, rules.ProjectRecoveredEmpty:
		material.Parts = []batch.ProjectionPartInput{{
			Disposition: batch.PartEmpty, ID: unit.Key.SegmentID, Count: 1, CaptureAt: unit.Position.CaptureAt,
			AudioEnd: unit.Position.CaptureAt + unit.DurationSeconds,
		}}
		return material, nil
	case rules.ProjectRecordEmpty, rules.ProjectSuperseded, rules.ProjectDeleted, rules.ProjectReplay, rules.ProjectHold,
		rules.ProjectWaitWriter, rules.ProjectRetry, rules.ProjectBlocked, rules.ProjectPrivacyFence:
		return batch.ProjectionMaterial{}, batch.ErrProjectionInvariant
	}
	return batch.ProjectionMaterial{}, batch.ErrProjectionInvariant
}

var _ batch.ProjectionInputs = ProjectionInputs{}
