package batch

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const fixtureText = "transient projection transcript"

var errLostProjectionReply = errors.New("lost projection reply")

func TestOrderedProjectionResumesReceiptsAndSettlesPartialThenComplete(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), Declarations()...)
	mem := newProjectionMemory()
	worker := ProjectWorker{
		Inputs: mem, Conversations: mem, Writes: mem, Followup: mem, Assign: fixtureAssignment,
		Completion: CompletionWorker{Inputs: mem, Ledger: mem, Usage: mem, Retention: mem},
	}
	first := projectionFixtureJob("first", 1)
	second := projectionFixtureJob("second", 2)
	// Offer the jobs in reverse insertion order before starting workers.
	for _, job := range []Job{second, first} {
		enqueueProjectFixture(t, h, job)
	}
	h.Start(map[string]queue.Handler{string(KindProject): worker})
	for _, job := range []Job{first, second} {
		verifyProjectionJobs(t, h, job)
	}
	mem.mu.Lock()
	defer mem.mu.Unlock()
	if want := []string{"first/0", "first/1", "partial", "second/0", "complete"}; !slices.Equal(mem.events, want) {
		t.Fatalf("effect order = %v, want %v", mem.events, want)
	}
	if mem.fairUse["content"] != 2500 || mem.fairUse["content:2500"] != 3500 || len(mem.fairUse) != 2 ||
		mem.billed != 6 || len(mem.retained) != 2 {
		t.Fatalf("usage = %v / %d, retention = %v", mem.fairUse, mem.billed, mem.retained)
	}
	if !slices.Equal(mem.chargeOrder, []string{"partial", "content", "content:2500", "complete"}) {
		t.Fatalf("billing and fair-use order = %v", mem.chargeOrder)
	}
	if mem.status.Status.Poll.Status != rules.PhoneCompleted || mem.head != 2 {
		t.Fatalf("view = %+v, projection head = %d", mem.status, mem.head)
	}
	if reports := h.Reports(); len(reports) > 0 {
		t.Fatalf("worker reports: %v", reports)
	}
}

func TestProjectionDoesNotReadPayloadBeforePredecessor(t *testing.T) {
	t.Parallel()
	mem := newProjectionMemory()
	g := queue.GuardedForTest(t, "owner", "ordered-job")
	p := ProjectWorker{Inputs: mem}
	progress, _, err := p.apply(t.Context(), g, projectionFixtureJob("second", 2))
	if err != nil || progress.delay == 0 || mem.materialReads != 0 {
		t.Fatalf("out of order assignment = %+v, reads = %d, error = %v", progress, mem.materialReads, err)
	}
}

func TestPhoneLedgerViewCarriesPrivacyAndAbsoluteRetry(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 11, 30, 23, 59, 0, 0, time.UTC)
	in := rules.PhonePollInput{
		Found: true, OwnerMatches: true, GenerationMatches: true, Now: now, Privacy: rules.PollPrivacyClear,
		Siblings: []rules.PollSibling{{State: rules.Held, AllowanceHeld: true}},
	}
	fields := derivePhoneStatus(in).LedgerFields()
	if fields["retry_at"] != now.Unix()+60 || fields["reason_code"] != rules.ReasonAllowanceHeld {
		t.Fatalf("allowance view = %v", fields)
	}
	in.GenerationMatches = false
	fields = derivePhoneStatus(in).LedgerFields()
	if len(fields) != 1 || fields["privacy_blocked"] != true {
		t.Fatalf("privacy view = %v", fields)
	}
}

func enqueueProjectFixture(t *testing.T, h *queuetest.Harness, job Job) {
	t.Helper()
	queued, err := NewJob(job)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := h.Store.Enqueue(t.Context(), queued); err != nil {
		t.Fatal(err)
	}
}

func verifyProjectionJobs(t *testing.T, h *queuetest.Harness, job Job) {
	t.Helper()
	n, err := NewJob(job)
	if err != nil {
		t.Fatal(err)
	}
	successor, err := orderedCompletion(n.Key, job)
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{n.Key, successor.Key} {
		settled := h.Settled(key)
		var receipt projectionCheckpoint
		if settled.State != queue.StateCompleted || settled.Step != StepSettled ||
			json.Unmarshal(settled.Checkpoint, &receipt) != nil || receipt.Sequence != job.LogSequence ||
			strings.Contains(string(settled.Checkpoint), fixtureText) || strings.Contains(string(settled.Meta), fixtureText) {
			t.Fatalf("missing or unsafe checkpoint: %+v", settled)
		}
	}
}

type projectionMemory struct {
	mu            sync.Mutex
	authority     Authority
	upload        Upload
	now           time.Time
	head          int64
	materialReads int
	assignments   map[string]AssignmentReceipt
	followups     map[string]bool
	receipts      map[int64]CompletionReceipt
	applied       map[int64]bool
	retained      map[string]bool
	fairUse       map[string]int64
	result        *rules.ContentResult
	boundaries    []rules.UsageBoundary
	priorCharge   float64
	billed        int64
	status        PhoneStatusWrite
	events        []string
	chargeOrder   []string
}

func newProjectionMemory() *projectionMemory {
	authority := Authority{Owner: Owner{ID: "owner", Epoch: 1}, UploadID: "bp_go_upload", ContentID: "content"}
	upload := Upload{OwnerID: "owner", Epoch: 1, UploadID: authority.UploadID, ContentID: authority.ContentID,
		Lane: rules.FreshLane, UsagePeriod: "2026-11", TotalFiles: 2}
	for _, id := range []string{"first", "second"} {
		key := UnitKey{OwnerID: authority.Owner.ID, Epoch: authority.Owner.Epoch, SegmentID: id}
		upload.Units = append(upload.Units, Unit{Key: key, UploadID: upload.UploadID})
	}
	return &projectionMemory{
		authority: authority, upload: upload, now: time.Date(2026, 11, 3, 1, 0, 0, 0, time.UTC),
		assignments: map[string]AssignmentReceipt{}, followups: map[string]bool{}, receipts: map[int64]CompletionReceipt{},
		applied: map[int64]bool{}, retained: map[string]bool{}, fairUse: map[string]int64{},
	}
}

func projectionFixtureJob(id string, sequence int64) Job {
	return Job{Kind: KindProject, OwnerID: "owner", Epoch: 1, SegmentID: id, UploadID: "bp_go_upload", LogSequence: sequence}
}

func (m *projectionMemory) LoadProjection(_ context.Context, g queue.Guarded, key UnitKey) (ProjectionSnapshot, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	i := slices.IndexFunc(m.upload.Units, func(u Unit) bool { return u.Key == key })
	if i < 0 {
		return ProjectionSnapshot{}, ErrProjectionInvariant
	}
	sequence := int64(i + 1)
	state := rules.ProjectionPending
	if sequence <= m.head {
		state = rules.ProjectionProjected
	}
	return ProjectionSnapshot{
		Unit: m.upload.Units[i], Upload: m.upload, Authority: m.authority,
		Input: rules.ProjectionInput{
			Entry: rules.LogEntry{Unit: key, Sequence: sequence, Result: ResultReceipt{Outcome: rules.Success}},
			Head:  rules.Head{ProjectedSequence: m.head}, State: state, Now: m.now,
		},
	}, g.Err()
}

func (m *projectionMemory) LoadProjectionMaterial(_ context.Context, g queue.Guarded, snapshot ProjectionSnapshot) (ProjectionMaterial, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.materialReads++
	parts := []ProjectionPartInput{{ID: "0", Index: 0, Count: 1, SpeechSeconds: 3.5}}
	if snapshot.Input.Entry.Sequence == 1 {
		parts = []ProjectionPartInput{{ID: "0", Index: 0, Count: 2, SpeechSeconds: 1.25}, {ID: "1", Index: 1, Count: 2, SpeechSeconds: 1.25}}
	}
	for i := range parts {
		parts[i].Payload = []byte(`{"transcript":"` + fixtureText + `"}`)
	}
	return ProjectionMaterial{Parts: parts}, g.Err()
}

func (m *projectionMemory) SettleProjection(_ context.Context, g queue.Guarded, _ UnitKey, seq int64, _ []EffectReceipt, _ rules.ProjectionDecision) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.head = seq
	return g.Err()
}

func (m *projectionMemory) FindCandidates(_ context.Context, g queue.Guarded, _ CandidateQuery) (ConversationReadSet, error) {
	return ConversationReadSet{}, g.Err()
}

func (m *projectionMemory) ReadConversations(_ context.Context, g queue.Guarded, _ Authority, _ []ConversationRow) ([]ConversationDocument, error) {
	return nil, g.Err()
}

func fixtureAssignment(in AssignmentInput) (AssignmentPlan, error) {
	if len(in.Prior) != in.Part.Index {
		return AssignmentPlan{}, ErrProjectionInvariant
	}
	target := "conversation-" + in.Snapshot.Unit.Key.SegmentID
	return AssignmentPlan{Group: ConversationWriteGroup{
		Mutations: []ConversationMutation{{Row: ConversationRow{Collection: "conversations", ID: target},
			Fields: map[string]json.RawMessage{"segments": in.Part.Payload}}},
		Receipt: AssignmentReceipt{Disposition: PartAssigned, EffectReceipt: EffectReceipt{SpeechSeconds: in.Part.SpeechSeconds},
			Outputs: []ProjectionOutput{{ConversationID: target, Created: true}}},
	}}, nil
}

func assignmentKey(id EffectID) string { return id.SegmentID + "/" + id.PartID }

func (m *projectionMemory) ReadAssignment(_ context.Context, g queue.Guarded, id EffectID) (AssignmentReceipt, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	receipt, found := m.assignments[assignmentKey(id)]
	return receipt, found, g.Err()
}

func (m *projectionMemory) ApplyWriteGroup(_ context.Context, g queue.Guarded, group ConversationWriteGroup) (AssignmentReceipt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	key := assignmentKey(group.ID)
	if m.assignments[key].Digest != "" {
		return AssignmentReceipt{}, ErrProjectionInvariant
	}
	m.assignments[key] = group.Receipt
	m.events = append(m.events, key)
	if key == "first/0" {
		return AssignmentReceipt{}, errLostProjectionReply
	}
	return group.Receipt, g.Err()
}

func (m *projectionMemory) ArmFollowup(_ context.Context, g queue.Guarded, req FollowupRequest) (FollowupReceipt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	part := req.Assignment
	m.followups[assignmentKey(part.ID)] = true
	return FollowupReceipt{ID: part.ID, Outputs: part.Outputs, Ready: true}, g.Err()
}

func (m *projectionMemory) LoadCompletion(_ context.Context, g queue.Guarded, _ Owner, _ string, sequence int64) (CompletionSnapshot, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	partial := m.result != nil && m.result.Outcome == rules.ContentPartial
	settlement := rules.SettlementInput{Upload: m.upload, Existing: m.result, PartialLedger: partial, PriorCharge: m.priorCharge}
	poll := rules.PhonePollInput{Found: true, OwnerMatches: true, GenerationMatches: true, JobID: m.upload.UploadID,
		Lane: m.upload.Lane, TotalFiles: m.upload.TotalFiles, Now: m.now, Privacy: rules.PollPrivacyClear}
	for i, unit := range m.upload.Units {
		sibling, state := m.completionSibling(unit, int64(i+1))
		settlement.Siblings = append(settlement.Siblings, sibling)
		poll.Siblings = append(poll.Siblings, state)
	}
	return CompletionSnapshot{
		Authority: m.authority, Settlement: settlement, Poll: poll, SeenSequence: sequence, StatusVersion: sequence,
		Usage: rules.UsageInput{Now: m.now, Boundaries: slices.Clone(m.boundaries), RetentionSeconds: 30 * 86400},
	}, g.Err()
}

func (m *projectionMemory) completionSibling(unit Unit, sequence int64) (rules.CompletionSibling, rules.PollSibling) {
	id := unit.Key.SegmentID
	s := rules.CompletionSibling{Sibling: rules.Sibling{SegmentID: id}, BindingVerified: true}
	if m.head < sequence {
		s.State, s.Recovery = rules.Held, rules.RecoveryFailedHeld
		return s, rules.PollSibling{State: s.State, Recovery: s.Recovery}
	}
	s.State, s.Projected, s.Outcome, s.Ready = rules.Committed, rules.ProjectionProjected, rules.Success, true
	speech := 0.0
	for _, part := range m.assignments {
		if part.ID.SegmentID == id {
			speech += part.SpeechSeconds
			s.Ready = s.Ready && m.followups[assignmentKey(part.ID)]
			s.Receipts = append(s.Receipts, rules.CompletionPart{Outputs: []rules.VisibleOutput{
				{ConversationID: part.ConversationID, Created: true},
			}})
		}
	}
	s.SpeechSeconds = &speech
	return s, rules.PollSibling{State: s.State}
}

func (m *projectionMemory) FindCompletion(_ context.Context, g queue.Guarded, _ Authority, seq int64) (CompletionReceipt, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	res, found := m.receipts[seq]
	return res, found, g.Err()
}

func (m *projectionMemory) PrepareCompletion(_ context.Context, g queue.Guarded, write CompletionWrite) (CompletionReceipt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	snapshot := write.Snapshot
	receipt := CompletionReceipt{
		Authority: snapshot.Authority, Sequence: snapshot.SeenSequence, Version: snapshot.StatusVersion,
		Decision: write.Decision, Usage: write.Usage, Status: write.Status,
	}
	m.receipts[receipt.Sequence] = receipt
	return receipt, g.Err()
}

func (m *projectionMemory) CommitCompletion(_ context.Context, g queue.Guarded, receipt CompletionReceipt) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.applied[receipt.Sequence] {
		return g.Err()
	}
	m.applied[receipt.Sequence] = true
	m.billed += receipt.Usage.BilledSeconds
	m.boundaries = slices.Clone(receipt.Usage.Boundaries)
	m.priorCharge = receipt.Decision.SpeechSeconds
	m.result = receipt.Decision.Result
	m.status = PhoneStatusWrite{Authority: receipt.Authority, Version: receipt.Version, Status: receipt.Status}
	event := "complete"
	if receipt.Decision.Partial {
		event = "partial"
	}
	m.events = append(m.events, event)
	m.chargeOrder = append(m.chargeOrder, event)
	return g.Err()
}

func (m *projectionMemory) PublishPhoneStatus(_ context.Context, g queue.Guarded, write PhoneStatusWrite) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if write.Version > m.status.Version {
		m.status = write
	}
	return g.Err()
}

func (m *projectionMemory) SettleUsage(_ context.Context, g queue.Guarded, _ Authority, step UsageStep) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if saved, found := m.fairUse[step.OnceKey]; found {
		if saved != step.Milliseconds {
			return ErrProjectionInvariant
		}
		return g.Err()
	}
	m.fairUse[step.OnceKey] = step.Milliseconds
	m.chargeOrder = append(m.chargeOrder, step.OnceKey)
	return errLostProjectionReply
}

func (m *projectionMemory) AcknowledgeRetention(_ context.Context, g queue.Guarded, _ CompletionReceipt, sibling UnitKey) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.retained[sibling.SegmentID] {
		return g.Err()
	}
	m.retained[sibling.SegmentID] = true
	if sibling.SegmentID == "first" {
		return errLostProjectionReply
	}
	return g.Err()
}
