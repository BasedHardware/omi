// Package batch coordinates admitted audio, including durable post-assignment
// jobs that settle and enqueue their successor in the same transaction.
package batch

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// FollowupKind runs post-assignment work outside the ordered assignment lane.
const FollowupKind = "batch_followup"

const (
	followQuiet          = "quiet"
	followIndex          = "index"
	followV3             = "v3"
	followBridge         = "bridge"
	followCopy           = "copy"
	followPublish        = "publish"
	followPlaybackV3     = "playback_v3"
	followArm            = "arm"
	followWake           = "wake"
	followComplete       = "complete"
	maxFollowupRedirects = 16
)

// FollowupDeclaration is registered alongside Declarations by the worker.
func FollowupDeclaration() queue.Kind {
	return queue.Kind{
		Name: FollowupKind, Formats: []int{Format},
		Steps:  []string{followQuiet, followIndex, followV3, followBridge, followCopy, followPublish, followPlaybackV3, followArm, followWake, followComplete, StepSettled},
		Causes: []queue.Cause{CauseInvalidJob, CauseStepFailed},
	}
}

// ErrFollowupGone means a source or destination was erased. A missing staged
// audio object is handled by the playback adapter and does not imply deletion.
var ErrFollowupGone = errors.New("batch follow-up: source or output erased")

// FollowupPart describes a receipted assignment part. None of these fields
// contain transcript text. Outputs are in assignment order (primary first).
type FollowupPart struct {
	Disposition           PartDisposition
	ID                    EffectID
	Outputs               []string
	OutputPolicies        []ProjectionOutput
	Donors                []string
	SourceConversationIDs []string
	Audio                 ObjectRef
	CaptureAt             float64
	Duration              float64
	PartStart             float64
	PartEnd               float64
	SpeakerScope          string
	IncomingSegments      int
	Protection            string
	Language              string
	Backfill              bool
	EndTail               bool
	Silent                bool
	Playback              bool
	PublishAudioFiles     bool
	Enrichment            bool
	Ready                 bool
	More                  bool
}

// FollowupPartFromAssignment binds the shell's committed assignment receipt
// and frozen intake facts. Policy details absent from the assignment receipt
// (such as incoming segment count) are supplied by the receipt loader.
func FollowupPartFromAssignment(r FollowupRequest) FollowupPart {
	unit := r.Snapshot.Unit
	a := r.Assignment
	part := FollowupPart{
		ID: a.ID, Disposition: a.Disposition, OutputPolicies: a.Outputs, Audio: a.Audio,
		SpeakerScope: a.SpeakerScope, IncomingSegments: a.IncomingSegments,
		CaptureAt: unit.Position.CaptureAt, Duration: unit.DurationSeconds,
		PartStart: a.CaptureAt, PartEnd: a.AudioEnd, SourceConversationIDs: unit.SourceConversationIDs,
		Protection: r.Snapshot.Upload.Binding.DataProtectionLevel,
		Language:   r.Snapshot.Upload.Binding.Language,
		Backfill:   unit.Priority != rules.Fresh, More: a.PartIndex+1 < a.PartCount,
	}
	for _, output := range a.Outputs {
		part.Outputs = append(part.Outputs, output.ConversationID)
		part.Playback = part.Playback || output.PlaybackRequired
	}
	return part
}

func (p FollowupPart) outputPolicy(id string) (ProjectionOutput, bool) {
	for _, output := range p.OutputPolicies {
		if output.ConversationID == id {
			return output, true
		}
	}
	return ProjectionOutput{}, false
}

// OutputLanguage is the selected language, with the frozen intake fallback.
func (p FollowupPart) OutputLanguage(id string) string {
	if output, ok := p.outputPolicy(id); ok && output.Language != "" {
		return output.Language
	}
	return p.Language
}

// EndTailFor reports whether the output has an absolute processing deadline.
func (p FollowupPart) EndTailFor(id string) bool {
	if output, ok := p.outputPolicy(id); ok {
		return output.EndTail
	}
	return p.EndTail
}

// NeedsEnrichment reports whether the assignment owes Python an obligation.
func (p FollowupPart) NeedsEnrichment(id string) bool {
	if output, ok := p.outputPolicy(id); ok {
		return output.EnrichmentRequired
	}
	return p.Enrichment
}

func (p FollowupPart) needsPlayback(id string) bool {
	if output, ok := p.outputPolicy(id); ok {
		return output.PlaybackRequired
	}
	return p.Playback
}

// FollowupSource exposes a complete, ordered assignment receipt and hands the
// completed unit back to the shell's sibling completion check.
type FollowupSource interface {
	LoadFollowup(ctx context.Context, g queue.Guarded, key UnitKey, part int) (FollowupPart, error)
	// SuppressFollowup records a part's terminal deletion in coordination storage
	// so completion cannot mistake a suppressed part for pending readiness.
	SuppressFollowup(ctx context.Context, g queue.Guarded, key UnitKey, part int) error
	FinishFollowup(ctx context.Context, g queue.Guarded, key UnitKey) ([]queue.NewJob, error)
}

// FollowupAssignmentEffects implement convergence after assignment
// (backend/database/conversations.py:6002-6032 and projection.py:1243-1285).
type FollowupAssignmentEffects interface {
	StopQuiet(ctx context.Context, g queue.Guarded, part FollowupPart) error
	ConvergeIndex(ctx context.Context, g queue.Guarded, part FollowupPart) error
	DispatchV3(ctx context.Context, g queue.Guarded, part FollowupPart) error
}

// FollowupPlaybackEffects reconcile redirects around object I/O
// (backend/utils/batch_pipeline/projection_followup.py:1010-1065).
type FollowupPlaybackEffects interface {
	ResolveRedirect(ctx context.Context, g queue.Guarded, part FollowupPart, from string) (string, error)
	CopyPlayback(ctx context.Context, g queue.Guarded, part FollowupPart, target, previousCopy string) (string, error)
	PublishPlayback(ctx context.Context, g queue.Guarded, part FollowupPart, target, copyReceipt string) (canonical string, err error)
	WakePlaybackV3(ctx context.Context, g queue.Guarded, part FollowupPart, target, copyReceipt string) (canonical string, err error)
}

// FollowupEnrichment commits a Python task obligation and the part's ready
// receipt together. Wake reads that operation's receipt, never arms a task
// and never runs enrichment (batch_pipeline_projection.py:506-565).
type FollowupEnrichment interface {
	Arm(ctx context.Context, g queue.Guarded, part FollowupPart, operation string) error
	Wake(ctx context.Context, g queue.Guarded, part FollowupPart, operation string) error
}

// Followup is the worker for all post-assignment steps.
type Followup struct {
	Source     FollowupSource
	Assignment FollowupAssignmentEffects
	Playback   FollowupPlaybackEffects
	Enrichment FollowupEnrichment
}

type followupCursor struct {
	Epoch        int64  `json:"epoch"`
	Part         int    `json:"part"`
	Output       int    `json:"output"`
	Hop          int    `json:"hop"`
	Target       string `json:"target,omitempty"`
	Copy         string `json:"copy,omitempty"`
	ArmOperation string `json:"arm_operation,omitempty"`
}

// NewFollowupJob is enqueued with DoneThen by the assignment worker after all
// parts are persisted. The source reloads the authoritative receipts at each step.
func NewFollowupJob(key UnitKey) (queue.NewJob, error) {
	cursor := followupCursor{Epoch: key.Epoch}
	return cursor.job(key, followQuiet)
}

func (c *followupCursor) job(key UnitKey, step string) (queue.NewJob, error) {
	if key.OwnerID == "" || key.SegmentID == "" || c.Epoch < 1 {
		return queue.NewJob{}, ErrInvalidJob
	}
	meta, err := json.Marshal(c)
	if err != nil {
		return queue.NewJob{}, fmt.Errorf("encode follow-up cursor: %w", err)
	}
	return queue.NewJob{
		Key:    fmt.Sprintf("bf:%d:%s:%d:%s:%s:%d:%d:%d", len(key.OwnerID), key.OwnerID, c.Epoch, key.SegmentID, step, c.Part, c.Output, c.Hop),
		Tenant: key.OwnerID, Kind: FollowupKind, Format: Format, Subject: key.SegmentID, Step: step, Meta: meta,
	}, nil
}

// Work runs a single phase and advances by enqueuing its successor with DoneThen.
func (f Followup) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job := run.Job()
	var cursor followupCursor
	if job.Kind != FollowupKind || job.Format != Format || json.Unmarshal(job.Meta, &cursor) != nil ||
		cursor.Epoch < 1 || cursor.Part < 0 || cursor.Output < 0 || cursor.Hop < 0 || cursor.Hop > maxFollowupRedirects {
		return queue.Fail(CauseInvalidJob)
	}
	key := UnitKey{OwnerID: job.Tenant, Epoch: cursor.Epoch, SegmentID: job.Subject}
	var next []queue.NewJob
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		if job.Step == followComplete {
			next, err = f.Source.FinishFollowup(ctx, g, key)
			return err
		}
		part, err := f.Source.LoadFollowup(ctx, g, key, cursor.Part)
		if err != nil && !errors.Is(err, ErrFollowupGone) {
			return err
		}
		step := followComplete
		if err == nil {
			step, err = f.advance(ctx, g, part, job.Step, &cursor)
		}
		if errors.Is(err, ErrFollowupGone) {
			index := cursor.Part
			err = f.Source.SuppressFollowup(ctx, g, key, index)
			step = cursor.finishPart(part)
		}
		if err != nil {
			return err
		}
		child, err := cursor.job(key, step)
		next = []queue.NewJob{child}
		return err
	})
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return queue.DoneThen(StepSettled, nil, next...)
}

// Exhausted parks durable work for explicit recovery.
func (Followup) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func (f Followup) advance(ctx context.Context, g queue.Guarded, part FollowupPart, step string, c *followupCursor) (string, error) {
	switch step {
	case followQuiet:
		if part.Ready {
			return c.finishPart(part), nil
		}
		if len(part.Outputs) == 0 {
			return followArm, nil
		}
		return followIndex, f.Assignment.StopQuiet(ctx, g, part)
	case followIndex:
		return followV3, f.Assignment.ConvergeIndex(ctx, g, part)
	case followV3:
		return followBridge, f.Assignment.DispatchV3(ctx, g, part)
	case followBridge, followCopy, followPublish, followPlaybackV3:
		return f.playbackStep(ctx, g, part, step, c)
	case followArm:
		c.ArmOperation = g.Operation(followArm)
		return followWake, f.Enrichment.Arm(ctx, g, part, c.ArmOperation)
	case followWake:
		if err := f.Enrichment.Wake(ctx, g, part, c.ArmOperation); err != nil {
			return "", err
		}
		return c.finishPart(part), nil
	default:
		return "", ErrInvalidJob
	}
}

func (c *followupCursor) finishPart(part FollowupPart) string {
	*c = followupCursor{Epoch: c.Epoch, Part: c.Part}
	if part.More {
		c.Part++
		return followQuiet
	}
	return followComplete
}

func (f Followup) playbackStep(ctx context.Context, g queue.Guarded, part FollowupPart, step string, c *followupCursor) (string, error) {
	if c.Output >= len(part.Outputs) {
		// Normalize the cursor: one arm identity for the part, regardless of redirects.
		*c = followupCursor{Epoch: c.Epoch, Part: c.Part}
		return followArm, nil
	}
	switch step {
	case followBridge:
		target, err := f.Playback.ResolveRedirect(ctx, g, part, part.Outputs[c.Output])
		c.Target = target
		if !part.needsPlayback(part.Outputs[c.Output]) {
			c.nextOutput()
			return followBridge, err
		}
		return followCopy, err
	case followCopy:
		ref, err := f.Playback.CopyPlayback(ctx, g, part, c.Target, c.Copy)
		c.Copy = ref
		return followPublish, err
	case followPublish:
		canonical, err := f.Playback.PublishPlayback(ctx, g, part, c.Target, c.Copy)
		return c.afterPlayback(canonical, followPlaybackV3, err)
	case followPlaybackV3:
		canonical, err := f.Playback.WakePlaybackV3(ctx, g, part, c.Target, c.Copy)
		next, err := c.afterPlayback(canonical, followBridge, err)
		if err == nil && next == followBridge {
			c.nextOutput()
		}
		return next, err
	default:
		return "", ErrInvalidJob
	}
}

func (c *followupCursor) afterPlayback(canonical, next string, err error) (string, error) {
	if err != nil {
		return "", err
	}
	if canonical == c.Target {
		return next, nil
	}
	c.Hop++
	if c.Hop > maxFollowupRedirects || canonical == "" {
		return "", ErrInvalidJob
	}
	c.Target = canonical
	return followCopy, nil
}

func (c *followupCursor) nextOutput() {
	*c = followupCursor{Epoch: c.Epoch, Part: c.Part, Output: c.Output + 1}
}
