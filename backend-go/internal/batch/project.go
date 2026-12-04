package batch

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	maxProjectParts   = 128
	maxReadRounds     = 6
	maxReplans        = 3
	priorProjectDelay = time.Second
)

// ProjectWorker runs assignment and its completion continuation on the same
// ordered lane. Its rule functions are pure Go and its reads and writes are guarded.
type ProjectWorker struct {
	Inputs        ProjectionInputs
	Conversations ProjectionConversations
	Writes        ProjectionWrites
	AtomicAssign  AtomicProjectionAssignment
	Followup      ProjectionFollowup
	// FollowupJob is the durable asynchronous alternative to Followup.
	// It returns a job outside the ordered lane, such as NewFollowupJob.
	FollowupJob func(UnitKey) (queue.NewJob, error)
	Assign      ProjectionAssignment
	Completion  CompletionWorker
}

type projectionJobMeta struct {
	jobInput
	Stage ProjectionStep `json:"projection_stage,omitempty"`
}

type projectionCheckpoint struct {
	Stage    ProjectionStep        `json:"stage"`
	Sequence int64                 `json:"sequence"`
	State    rules.ProjectionState `json:"projection_state,omitempty"`
	Parts    []string              `json:"parts,omitempty"`
	Version  int64                 `json:"status_version,omitempty"`
}

type projectionProgress struct {
	state    rules.ProjectionState
	parts    []string
	followup bool
	delay    time.Duration
}

// Work resumes the next ordered projection step.
func (p ProjectWorker) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	queued := run.Job()
	job, err := DecodeJob(queued)
	if err != nil || job.Kind != KindProject {
		return queue.Fail(CauseInvalidJob)
	}
	var meta projectionJobMeta
	if err := json.Unmarshal(queued.Meta, &meta); err != nil {
		return queue.Fail(CauseInvalidJob)
	}
	switch meta.Stage {
	case "", ProjectAssign:
		return p.workAssignment(ctx, run, job)
	case ProjectComplete:
		return p.Completion.work(ctx, run, job)
	}
	return queue.Fail(CauseInvalidJob)
}

// Exhausted parks an unresolved ordered obligation for explicit recovery.
func (p ProjectWorker) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func (p ProjectWorker) workAssignment(ctx context.Context, run *queue.Run, job Job) queue.Outcome {
	var progress projectionProgress
	err := run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		var err error
		progress, job.UploadID, err = p.apply(ctx, g, job)
		return err
	})
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	if progress.delay > 0 {
		return queue.Yield(CausePriorProject, progress.delay)
	}
	next, err := orderedCompletion(run.Job().Key, job)
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	data := projectionCheckpoint{Stage: ProjectAssign, Sequence: job.LogSequence, State: progress.state, Parts: progress.parts}
	if p.FollowupJob != nil && progress.followup {
		followup, err := p.FollowupJob(UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID})
		if err != nil {
			return queue.FromError(err, CauseStepFailed)
		}
		return doneProjection(data, followup, next)
	}
	return doneProjection(data, next)
}

// orderedCompletion sorts immediately after its triggering assignment, ahead
// of the next log entry. It has its own key for every triggering segment, even
// when multiple entries settle the same upload.
func orderedCompletion(parentKey string, job Job) (queue.NewJob, error) {
	next, err := NewJob(job)
	if err != nil {
		return queue.NewJob{}, err
	}
	meta := projectionJobMeta{
		Epoch: job.Epoch, UploadID: job.UploadID, LogSequence: job.LogSequence, Stage: ProjectComplete,
	}
	data, err := json.Marshal(meta)
	if err != nil {
		return queue.NewJob{}, fmt.Errorf("marshal completion input: %w", err)
	}
	next.Key = "bjc:" + queue.OperationID(parentKey, string(ProjectComplete))
	next.SortKey += ":1"
	next.Meta = data
	return next, nil
}

func doneProjection(data projectionCheckpoint, next ...queue.NewJob) queue.Outcome {
	checkpoint, err := json.Marshal(data)
	if err != nil {
		return queue.FromError(err, CauseStepFailed)
	}
	return queue.DoneThen(StepSettled, checkpoint, next...)
}

func (p ProjectWorker) apply(ctx context.Context, g queue.Guarded, job Job) (projectionProgress, string, error) {
	key := UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID}
	snapshot, err := p.Inputs.LoadProjection(ctx, g, key)
	if err != nil {
		return projectionProgress{}, "", err
	}
	if err = validProjectionSnapshot(g, job, snapshot); err != nil {
		return projectionProgress{}, "", err
	}
	progress, err := p.projectHead(ctx, g, snapshot)
	return progress, snapshot.Upload.UploadID, err
}

func validProjectionSnapshot(g queue.Guarded, job Job, snapshot ProjectionSnapshot) error {
	key := UnitKey{OwnerID: job.OwnerID, Epoch: job.Epoch, SegmentID: job.SegmentID}
	upload := snapshot.Upload
	auth := snapshot.Authority
	if g.Tenant() != key.OwnerID || snapshot.Unit.Key != key || snapshot.Input.Entry.Unit != key ||
		snapshot.Input.Entry.Sequence != job.LogSequence || job.UploadID != "" && job.UploadID != upload.UploadID ||
		upload.OwnerID != key.OwnerID || upload.Epoch != key.Epoch || upload.UploadID == "" ||
		snapshot.Unit.UploadID != upload.UploadID || auth.Owner != (Owner{ID: key.OwnerID, Epoch: key.Epoch}) ||
		auth.UploadID != upload.UploadID || auth.ContentID != upload.ContentID || auth.ContentID == "" ||
		auth.PrivacyGeneration != upload.PrivacyGeneration || auth.PrivacyGeneration != snapshot.Unit.PrivacyGeneration {
		return ErrProjectionInvariant
	}
	return nil
}

// Python checks the predecessor before assignment and advances only a settled
// head (batch_pipeline_projection_session.py:416-477,647-715).
func (p ProjectWorker) projectHead(ctx context.Context, g queue.Guarded, snapshot ProjectionSnapshot) (projectionProgress, error) {
	input := snapshot.Input
	switch {
	case input.Head.ProjectedSequence >= input.Entry.Sequence:
		if input.State == rules.ProjectionPending || input.State == "" {
			return projectionProgress{}, ErrProjectionInvariant
		}
		return projectProgress(input, input.State), nil
	case input.Head.ProjectedSequence != input.Entry.Sequence-1:
		return projectionProgress{delay: priorProjectDelay}, nil
	}
	var receipts []EffectReceipt
	if input.State != rules.ProjectionFenced && input.State != rules.ProjectionHeld {
		var err error
		receipts, err = p.projectParts(ctx, g, snapshot, &input)
		if err != nil {
			return projectionProgress{}, err
		}
	}
	decision := rules.ProjectParts(input)
	if !decision.Advance {
		return projectionProgress{delay: projectDelay(input.Now, decision.WakeAt)}, nil
	}
	if err := p.Inputs.SettleProjection(ctx, g, snapshot.Unit.Key, input.Entry.Sequence, receipts, decision); err != nil {
		return projectionProgress{}, err
	}
	return projectProgress(input, decision.State), nil
}

func projectProgress(input rules.ProjectionInput, state rules.ProjectionState) projectionProgress {
	return projectionProgress{state: state, parts: input.PlannedPartIDs, followup: slices.ContainsFunc(
		input.AppliedParts, func(part rules.ProjectionPart) bool { return part.ConversationID != "" },
	)}
}

// Parts are processed in order against the writes from the preceding part
// (projection.py:1143-1164,1299-1300). Follow-up must be ready before the
// settled projection can make this sibling eligible for upload completion.
func (p ProjectWorker) projectParts(ctx context.Context, g queue.Guarded, snapshot ProjectionSnapshot, input *rules.ProjectionInput) ([]EffectReceipt, error) {
	material, err := p.Inputs.LoadProjectionMaterial(ctx, g, snapshot)
	if err != nil {
		return nil, err
	}
	if material.RetryAt.After(input.Now) {
		return nil, projectionWait(input.Now, material.RetryAt)
	}
	if len(material.Parts) > maxProjectParts {
		return nil, ErrProjectionInvariant
	}
	if material.HoldReason != "" {
		input.State, input.HoldReason = rules.ProjectionHeld, material.HoldReason
		return nil, nil
	}
	input.PlannedPartIDs = make([]string, 0, len(material.Parts))
	input.AppliedParts = make([]rules.ProjectionPart, 0, len(material.Parts))
	prior := make([]AssignmentReceipt, 0, len(material.Parts))
	effects := make([]EffectReceipt, 0, len(material.Parts))
	for index, part := range material.Parts {
		if part.ID == "" || slices.Contains(input.PlannedPartIDs, part.ID) || part.Index != index || part.Count != len(material.Parts) {
			return nil, ErrProjectionInvariant
		}
		input.PlannedPartIDs = append(input.PlannedPartIDs, part.ID)
		result, err := p.assignPart(ctx, g, AssignmentInput{Snapshot: snapshot, Part: part, Policy: material.Policy, Prior: prior})
		if err != nil {
			return nil, err
		}
		if result.Disposition == PartHeld {
			if result.HoldReason == "" {
				return nil, ErrProjectionInvariant
			}
			input.State, input.HoldReason = rules.ProjectionHeld, result.HoldReason
		}
		if err := p.finishPart(ctx, g, snapshot, &result); err != nil {
			return nil, err
		}
		prior = append(prior, result)
		effects = append(effects, result.EffectReceipt)
		input.AppliedParts = append(input.AppliedParts, rules.ProjectionPart{
			ID: part.ID, ConversationID: result.ConversationID, Digest: result.Digest, SpeechSeconds: result.SpeechSeconds,
		})
	}
	return effects, nil
}

func (p ProjectWorker) assignPart(ctx context.Context, g queue.Guarded, input AssignmentInput) (AssignmentReceipt, error) {
	snapshot, part := input.Snapshot, input.Part
	id := EffectID{Authority: snapshot.Authority, SegmentID: snapshot.Unit.Key.SegmentID, PartID: part.ID}
	id.Authority.ConversationIDs = slices.Concat(id.Authority.ConversationIDs, part.PrivacyConversationIDs)
	for range maxReplans {
		receipt, err := p.readOrAssignPart(ctx, g, input, id)
		if errors.Is(err, ErrProjectionConflict) {
			continue
		}
		if err != nil {
			return AssignmentReceipt{}, err
		}
		if !matchingPart(id, receipt.ID) || receipt.PartIndex != part.Index || receipt.PartCount != part.Count || receipt.Digest == "" {
			return AssignmentReceipt{}, ErrProjectionInvariant
		}
		return receipt, nil
	}
	return AssignmentReceipt{}, ErrProjectionConflict
}

func (p ProjectWorker) readOrAssignPart(ctx context.Context, g queue.Guarded, input AssignmentInput, id EffectID) (AssignmentReceipt, error) {
	if p.AtomicAssign != nil && input.Part.Disposition == "" {
		return p.AtomicAssign.AssignPart(ctx, g, input, func(observed AssignmentInput) (AssignmentPlan, error) {
			plan, err := p.Assign(observed)
			if err != nil {
				return AssignmentPlan{}, err
			}
			plan.Group.ReadSet = observed.ReadSet
			return prepareAssignment(observed, id, plan)
		})
	}
	receipt, found, err := p.Writes.ReadAssignment(ctx, g, id)
	if err != nil || found {
		return receipt, err
	}
	plan := AssignmentPlan{Group: ConversationWriteGroup{Receipt: AssignmentReceipt{Disposition: input.Part.Disposition}}}
	if input.Part.Disposition == "" {
		plan, err = p.planPart(ctx, g, input, id.Authority)
		if err != nil {
			return AssignmentReceipt{}, err
		}
	}
	prepared, err := prepareAssignment(input, id, plan)
	if err != nil {
		return AssignmentReceipt{}, err
	}
	return p.Writes.ApplyWriteGroup(ctx, g, prepared.Group)
}

func prepareAssignment(input AssignmentInput, id EffectID, plan AssignmentPlan) (AssignmentPlan, error) {
	if plan.RetryAt.After(input.Snapshot.Input.Now) {
		return AssignmentPlan{}, projectionWait(input.Snapshot.Input.Now, plan.RetryAt)
	}
	if len(plan.PointReads) > 0 {
		return plan, nil
	}
	part := input.Part
	group := &plan.Group
	if plan.HoldReason != "" {
		group.Mutations = nil
		group.Receipt.Disposition = PartHeld
		group.Receipt.HoldReason = plan.HoldReason
	}
	group.ID = id
	group.Receipt.ID = id
	group.Receipt.PartIndex, group.Receipt.PartCount = part.Index, part.Count
	group.Receipt.Audio, group.Receipt.CaptureAt, group.Receipt.AudioEnd = part.Audio, part.CaptureAt, part.AudioEnd
	if err := bindWriteGroup(group); err != nil {
		return AssignmentPlan{}, err
	}
	return plan, nil
}

func (p ProjectWorker) planPart(ctx context.Context, g queue.Guarded, input AssignmentInput, authority Authority) (AssignmentPlan, error) {
	query := CandidateQuery{Authority: authority, Unit: input.Snapshot.Unit, Part: input.Part, Policy: input.Policy}
	readSet, err := p.Conversations.FindCandidates(ctx, g, query)
	if err != nil {
		return AssignmentPlan{}, err
	}
	for range maxReadRounds {
		input.ReadSet = readSet
		plan, err := p.Assign(input)
		if err != nil {
			return AssignmentPlan{}, err
		}
		if len(plan.PointReads) == 0 {
			plan.Group.ReadSet = readSet
			return plan, nil
		}
		documents, err := p.Conversations.ReadConversations(ctx, g, authority, plan.PointReads)
		if err != nil {
			return AssignmentPlan{}, err
		}
		readSet.Documents = append(readSet.Documents, documents...)
	}
	return AssignmentPlan{}, ErrProjectionInvariant
}

func (p ProjectWorker) finishPart(ctx context.Context, g queue.Guarded, snapshot ProjectionSnapshot, result *AssignmentReceipt) error {
	switch result.Disposition {
	case PartAssigned:
		if p.FollowupJob != nil {
			return nil
		}
		ready, err := p.Followup.ArmFollowup(ctx, g, FollowupRequest{Snapshot: snapshot, Assignment: *result})
		if err != nil {
			return err
		}
		if !matchingPart(result.ID, ready.ID) {
			return ErrProjectionInvariant
		}
		if !ready.Ready {
			return projectionWait(snapshot.Input.Now, time.Time{})
		}
		if len(ready.Outputs) > 0 {
			result.Outputs = ready.Outputs
			result.ConversationID = ready.Outputs[0].ConversationID
		}
	case PartEmpty, PartSuperseded, PartDeleted, PartHeld:
		return nil
	default:
		return ErrProjectionInvariant
	}
	return nil
}

func matchingPart(want, got EffectID) bool {
	a, b := want.Authority, got.Authority
	return want.PartID == got.PartID && want.SegmentID == got.SegmentID && a.Owner == b.Owner &&
		a.UploadID == b.UploadID && a.ContentID == b.ContentID && a.PrivacyGeneration == b.PrivacyGeneration
}

func projectDelay(now, due time.Time) time.Duration {
	return max(priorProjectDelay, due.Sub(now))
}

var errProjectionWaiting = errors.New("batch: waiting for projection readiness")

func projectionWait(now, at time.Time) error {
	return queue.Classify(errProjectionWaiting, queue.Yield(CausePriorProject, projectDelay(now, at)))
}

// bindWriteGroup hashes the exact output and preconditions. The receipt carries
// the digest only. Snapshot fields are used for planning in memory and need only
// their row revisions at the write boundary.
func bindWriteGroup(group *ConversationWriteGroup) error {
	group.ReadSet.Documents = slices.Clone(group.ReadSet.Documents)
	for i := range group.ReadSet.Documents {
		group.ReadSet.Documents[i].Fields = nil
	}
	receipt := &group.Receipt
	receipt.Digest, receipt.Changed = "", false
	switch receipt.Disposition {
	case PartAssigned:
		if len(receipt.Outputs) == 0 {
			return ErrProjectionInvariant
		}
		receipt.ConversationID = receipt.Outputs[0].ConversationID
	case PartEmpty, PartSuperseded, PartDeleted, PartHeld:
		if len(group.Mutations) != 0 || len(receipt.Outputs) != 0 || receipt.ConversationID != "" {
			return ErrProjectionInvariant
		}
		receipt.SpeechSeconds = 0
	default:
		return ErrProjectionInvariant
	}
	data, err := json.Marshal(assignmentDigestFields(*group))
	if err != nil {
		return fmt.Errorf("encode assignment digest: %w", err)
	}
	digest := sha256.Sum256(data)
	receipt.Digest = hex.EncodeToString(digest[:])
	return nil
}

func assignmentDigestFields(group ConversationWriteGroup) map[string]any {
	id, r := group.ID, group.Receipt
	auth := id.Authority
	readRows := make([][3]string, 0, len(group.ReadSet.Documents))
	for _, doc := range group.ReadSet.Documents {
		readRows = append(readRows, [3]string{doc.Row.Collection, doc.Row.ID, doc.Revision})
	}
	writes := make([]map[string]any, 0, len(group.Mutations))
	for _, write := range group.Mutations {
		writes = append(writes, map[string]any{
			"collection": write.Row.Collection, "id": write.Row.ID, "fields": write.Fields,
			"remove": write.RemoveFields, "delete": write.Delete,
		})
	}
	return map[string]any{
		"owner": auth.Owner.ID, "epoch": auth.Owner.Epoch, "generation": auth.PrivacyGeneration,
		"upload": auth.UploadID, "content": auth.ContentID, "conversation_ids": auth.ConversationIDs,
		"segment": id.SegmentID, "part": id.PartID, "reads": readRows,
		"candidate_ids": group.ReadSet.CandidateIDs, "candidate_version": group.ReadSet.CandidateRevision,
		"writes": writes, "disposition": r.Disposition, "hold_reason": r.HoldReason,
		"index": r.PartIndex, "count": r.PartCount, "speech": r.SpeechSeconds,
		"incoming_segment_count": r.IncomingSegments, "speaker_scope": r.SpeakerScope,
		"audio_uri": r.Audio.URI, "audio_generation": r.Audio.Generation,
		"capture_at": r.CaptureAt, "audio_end": r.AudioEnd, "outputs": assignmentDigestOutputs(r.Outputs),
	}
}

func assignmentDigestOutputs(outputs []ProjectionOutput) []map[string]any {
	fields := make([]map[string]any, 0, len(outputs))
	for _, out := range outputs {
		intervals := make([][2]float64, 0, len(out.Survivors))
		for _, span := range out.Survivors {
			intervals = append(intervals, [2]float64{span.Start, span.End})
		}
		fields = append(fields, map[string]any{
			"id": out.ConversationID, "revision": out.ContentRevision, "language": out.Language,
			"created": out.Created, "playback": out.PlaybackRequired, "enrichment": out.EnrichmentRequired,
			"end_tail": out.EndTail, "survivors": intervals,
		})
	}
	return fields
}
