package batch

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

var errTestLostReply = errors.New("lost reply")

func batchUpload() Upload {
	audio := ObjectRef{URI: "gs://stage/file", Generation: 17}
	unit := Unit{
		Key: UnitKey{OwnerID: "owner", Epoch: 5, SegmentID: "a"}, Format: Format, UploadID: "first",
		Position: rules.Position{SegmentID: "a", CaptureAt: 1}, DurationSeconds: 10, Audio: audio,
		Kind: rules.Conversation, Route: rules.Parakeet, Funding: rules.Platform,
		CustodyDeadline: time.Unix(2000000000, 0),
	}
	other := unit
	other.Key.SegmentID, other.Position.SegmentID, other.Ordinal = "b", "b", 1
	other.CaptureSourceID = "source-only"
	return Upload{
		OwnerID: "owner", Epoch: 5, UploadID: "first", ContentID: "content",
		Lane: rules.FreshLane, TotalFiles: 1, Archive: []ObjectRef{audio}, Units: []Unit{unit, other},
	}
}

type admissionMemory struct {
	mu        sync.Mutex
	queue     *queue.Store
	upload    Upload
	prepared  rules.AdmissionDecision
	receipt   AdmissionReceipt
	activated []queue.NewJob
	lostReply bool
	funding   rules.AdmissionInput
}

func (m *admissionMemory) PrepareUpload(ctx context.Context, a queue.Admitting, upload Upload, decision rules.AdmissionDecision, recovery queue.NewJob) (rules.AdmissionDecision, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := a.Err(); err != nil {
		return rules.AdmissionDecision{}, err
	}
	if m.prepared.Digest != "" {
		return rules.DecideAdmission(rules.AdmissionInput{Upload: upload, Existing: &m.prepared}, decision.Digest), nil
	}
	if _, err := m.queue.Enqueue(ctx, recovery); err != nil {
		return rules.AdmissionDecision{}, err
	}
	m.upload, m.prepared = upload, decision
	return decision, nil
}

func (m *admissionMemory) Prepare(context.Context, queue.Admitting, rules.AdmissionDecision) (rules.AdmissionDecision, error) {
	return rules.AdmissionDecision{}, queue.ErrState
}

func (m *admissionMemory) Activate(_ context.Context, a queue.Admitting, _ AdmissionReceipt, jobs []queue.NewJob) error {
	if err := a.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	m.activated = jobs
	return nil
}

func (m *admissionMemory) Prepared(_ context.Context, g queue.Guarded, _ Owner, _ string) (rules.AdmissionDecision, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.prepared, g.Err()
}

func (m *admissionMemory) PreparedAuthority(_ context.Context, g queue.Guarded, _ Owner, _ string) (Authority, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return uploadAuthority(m.upload), g.Err()
}

func (m *admissionMemory) RecoverAdmission(_ context.Context, g queue.Guarded, _ AdmissionReceipt, jobs []queue.NewJob) error {
	if err := g.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	m.activated = jobs
	return nil
}

func (*admissionMemory) CancelPreparation(context.Context, queue.Guarded, Owner, string) error {
	return errors.New("unexpected cancellation")
}

func (m *admissionMemory) ObserveAdmission(_ context.Context, a queue.Admitting, _ Authority) (rules.AdmissionInput, error) {
	return m.funding, a.Err()
}

func (m *admissionMemory) BindAdmission(_ context.Context, a queue.Admitting, receipt AdmissionReceipt) (AdmissionReceipt, error) {
	if err := a.Err(); err != nil {
		return AdmissionReceipt{}, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.receipt.Digest == "" {
		m.receipt = receipt
	}
	if m.lostReply {
		m.lostReply = false
		return AdmissionReceipt{}, errTestLostReply
	}
	return m.receipt, nil
}

func (m *admissionMemory) FindAdmission(_ context.Context, g queue.Guarded, _ Authority) (AdmissionReceipt, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.receipt, m.receipt.Digest != "", g.Err()
}

type admissionTestClock struct{}

func (admissionTestClock) AdmissionNow(_ context.Context, a queue.Admitting) (time.Time, error) {
	return time.Unix(1700000000, 0), a.Err()
}

func (admissionTestClock) WorkerNow(_ context.Context, g queue.Guarded) (time.Time, error) {
	return time.Unix(1700000000, 0), g.Err()
}

func TestAdmissionInitializationReconcilesLostBindReply(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), append(Declarations(), AdmissionRecoveryDeclaration())...)
	memory := &admissionMemory{queue: h.Store, lostReply: true}
	admission := Admission{Queue: h.Store, Prepare: memory, Intake: memory, Facts: memory, Ledger: memory, Clock: admissionTestClock{}}
	upload := batchUpload()

	got, err := admission.Admit(t.Context(), upload)
	if got.Disposition != rules.Retry503 || !errors.Is(err, errTestLostReply) || len(memory.activated) != 0 {
		t.Fatalf("lost-bind reply = %+v, %v; active = %d", got, err, len(memory.activated))
	}
	h.Start(map[string]queue.Handler{AdmissionRecoveryKind: admission})
	job := h.Settled(admissionRecoveryJob(upload).Key)
	if *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("recovery outcome = %v", *job.Outcome)
	}
	memory.mu.Lock()
	count := len(memory.activated)
	ids := len(memory.receipt.Authority.ConversationIDs)
	memory.mu.Unlock()
	if count != 2 || ids != 1 {
		t.Fatalf("recovery activated %d siblings, with %d privacy subjects", count, ids)
	}
	upload.UploadID = "different-proposed-handle"
	for i := range upload.Units {
		upload.Units[i].UploadID = upload.UploadID
	}
	got, err = admission.Admit(t.Context(), upload)
	if err != nil || got.Disposition != rules.CacheHit || got.UploadID != "first" {
		t.Fatalf("retry = %+v, %v", got, err)
	}
	upload.Units[1].Audio.Generation++
	got, err = admission.Admit(t.Context(), upload)
	if err != nil || got.Disposition != rules.Busy || got.UploadID != "first" {
		t.Fatalf("changed retry = %+v, %v", got, err)
	}
}
