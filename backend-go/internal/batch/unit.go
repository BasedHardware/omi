// Package batch coordinates admitted audio through compute, ordered commit,
// projection, upload completion and retention.
package batch

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Format is version one of the queue input and checkpoint.
const Format = 1

// Unit is an immutable admitted audio segment.
type Unit = rules.Unit

// UnitKey identifies a segment in one owner's engine epoch.
type UnitKey = rules.UnitKey

// Upload binds all staged siblings of one public upload.
type Upload = rules.Upload

// ResultReceipt identifies the immutable result object.
type ResultReceipt = rules.ResultReceipt

// ObjectRef pins a staged or result object's generation.
type ObjectRef = rules.ObjectRef

// Kind names a batch queue kind.
type Kind string

// Queue kinds for compute and its downstream obligations.
const (
	KindComputeFresh  Kind = "batch_compute_fresh"
	KindComputeRecent Kind = "batch_compute_recent"
	KindComputeDeep   Kind = "batch_compute_deep"
	KindProvider      Kind = "batch_provider"
	KindCommit        Kind = "batch_commit"
	KindProject       Kind = "batch_project"
	KindComplete      Kind = "batch_complete"
	KindRetain        Kind = "batch_retain"
)

// Steps are durable queue markers. Speech and compute are also operation names.
const (
	StepCompute  = "compute"
	StepSpeech   = "speech"
	StepCommit   = "commit"
	StepProject  = "project"
	StepComplete = "complete"
	StepRetain   = "retain"
	StepSettled  = "settled"
)

// Causes emitted by the family before adapter causes are added.
const (
	CauseInvalidJob   queue.Cause = "batch_invalid_job"
	CauseUnwired      queue.Cause = "batch_unwired"
	CauseStepFailed   queue.Cause = "batch_step_failed"
	CauseHeadWait     queue.Cause = "batch_head_wait"
	CausePriorProject queue.Cause = "batch_prior_project"
)

// Kinds lists the family kinds in declaration order, with fresh compute first.
func Kinds() []Kind {
	return []Kind{KindComputeFresh, KindComputeRecent, KindComputeDeep, KindProvider, KindCommit, KindProject, KindComplete, KindRetain}
}

func (k Kind) declaration() (prefix, step string, paid bool) {
	switch k {
	case KindComputeFresh, KindComputeRecent, KindComputeDeep:
		return "bc:", StepCompute, true
	case KindProvider:
		return "bp:", StepSpeech, true
	case KindCommit:
		return "bk:", StepCommit, false
	case KindProject:
		return "bj:", StepProject, false
	case KindComplete:
		return "bu:", StepComplete, false
	case KindRetain:
		return "br:", StepRetain, false
	}
	return "", "", false
}

// Declarations builds the registry. K12 registers it only with real handlers and ports.
func Declarations(adapterCauses ...queue.Cause) []queue.Kind {
	kinds := Kinds()
	result := make([]queue.Kind, 0, len(kinds))
	for _, kind := range kinds {
		_, step, paid := kind.declaration()
		result = append(result, queue.Kind{
			Name: string(kind), PaidProcessing: paid, Formats: []int{Format},
			Steps: []string{step, StepSettled},
			Causes: slices.Concat([]queue.Cause{
				CauseInvalidJob, CauseUnwired, CauseStepFailed, CauseHeadWait, CausePriorProject,
			}, adapterCauses),
		})
	}
	return append(result, FollowupDeclaration())
}

// Job describes one queue obligation. Keys are stable across retries and include
// the epoch so an old owner's retained job or key tombstone cannot bind a new epoch.
type Job struct {
	Kind            Kind
	OwnerID         string
	Epoch           int64
	SegmentID       string
	UploadID        string
	LogSequence     int64
	CommitReceipt   *ResultReceipt
	RetentionAt     time.Time
	Initializing    bool
	FundingExempt   bool
	CustodyDeadline time.Time
	AudioDuration   time.Duration
	RunAt           time.Time
}

type jobInput struct {
	Epoch       int64          `json:"epoch"`
	UploadID    string         `json:"upload_id,omitempty"`
	LogSequence int64          `json:"log_sequence,omitempty"`
	Receipt     *storedReceipt `json:"result,omitempty"`
}

type storedObject struct {
	URI        string `json:"uri"`
	Generation int64  `json:"generation"`
}

type storedVAD struct {
	State          string `json:"state"`
	Version        int    `json:"version"`
	SpeechSamples  int64  `json:"speech_samples"`
	CaptureSamples int64  `json:"captured_samples"`
	SampleRateHz   int    `json:"sample_rate_hz"`
	InputURISHA256 string `json:"input_uri_sha256"`
}

type storedReceipt struct {
	Operation         string          `json:"operation"`
	Object            storedObject    `json:"object"`
	Outcome           rules.Outcome   `json:"outcome"`
	SpeechSeconds     *float64        `json:"speech_seconds,omitempty"`
	VAD               *storedVAD      `json:"worker_vad_receipt,omitempty"`
	LanguageReceipt   json.RawMessage `json:"language_receipt,omitempty"`
	WorkerImageDigest string          `json:"worker_image_digest,omitempty"`
}

func storeReceipt(r ResultReceipt) *storedReceipt {
	return &storedReceipt{
		Operation: r.Operation, Object: storedObject(r.Object), Outcome: r.Outcome, SpeechSeconds: r.SpeechSeconds,
		VAD: (*storedVAD)(r.VAD), LanguageReceipt: r.LanguageReceipt, WorkerImageDigest: r.WorkerImageDigest,
	}
}

func (r *storedReceipt) receipt() *ResultReceipt {
	return &ResultReceipt{
		Operation: r.Operation, Object: ObjectRef(r.Object), Outcome: r.Outcome, SpeechSeconds: r.SpeechSeconds,
		VAD: (*rules.VADReceipt)(r.VAD), LanguageReceipt: r.LanguageReceipt, WorkerImageDigest: r.WorkerImageDigest,
	}
}

func (r *storedReceipt) valid() bool {
	return r != nil && r.Operation != "" && r.Object.URI != "" && r.Object.Generation > 0
}

// ErrInvalidJob identifies an undeclared or incomplete obligation.
var ErrInvalidJob = errors.New("batch: invalid job")

// NewJob translates a batch obligation to queue format one. A commit job loads
// its immutable receipt from Meta, written atomically with compute settlement.
func NewJob(job Job) (queue.NewJob, error) {
	prefix, step, _ := job.Kind.declaration()
	subject := job.SegmentID
	switch job.Kind {
	case KindComplete:
		subject = job.UploadID
	case KindRetain:
		if job.RetentionAt.IsZero() {
			return queue.NewJob{}, ErrInvalidJob
		}
		subject = job.RetentionAt.UTC().Format(time.DateOnly)
	case KindComputeFresh, KindComputeRecent, KindComputeDeep, KindProvider, KindCommit, KindProject:
	}
	if prefix == "" || job.OwnerID == "" || job.Epoch <= 0 || subject == "" {
		return queue.NewJob{}, ErrInvalidJob
	}
	in := jobInput{Epoch: job.Epoch, UploadID: job.UploadID, LogSequence: job.LogSequence}
	if job.Kind == KindCommit && job.CommitReceipt != nil {
		in.Receipt = storeReceipt(*job.CommitReceipt)
	}
	if job.Kind == KindCommit && !in.Receipt.valid() {
		return queue.NewJob{}, ErrInvalidJob
	}
	meta, err := json.Marshal(in)
	if err != nil {
		return queue.NewJob{}, fmt.Errorf("marshal batch job: %w", err)
	}
	n := queue.NewJob{
		Key:    fmt.Sprintf("%s%d:%s:%d:%s", prefix, len(job.OwnerID), job.OwnerID, job.Epoch, subject),
		Tenant: job.OwnerID, Kind: string(job.Kind), Format: Format, Subject: subject, Step: step, Meta: meta,
		Initializing: job.Initializing, FundingExempt: job.FundingExempt, CustodyDeadline: job.CustodyDeadline,
		AudioDuration: job.AudioDuration, RunAt: job.RunAt,
	}
	if job.Kind == KindProject {
		if job.LogSequence < 1 {
			return queue.NewJob{}, ErrInvalidJob
		}
		lane := "p"
		n.OrderKey, n.OrderAt, n.SortKey = &lane, time.Unix(0, 0).UTC(), fmt.Sprintf("%020d", job.LogSequence)
	}
	return n, nil
}

// DecodeJob reads the job identity and durable references from queue format one.
func DecodeJob(j queue.Job) (Job, error) {
	var in jobInput
	kind := Kind(j.Kind)
	prefix, _, _ := kind.declaration()
	if j.Format != Format || prefix == "" || j.Tenant == "" || j.Subject == "" || json.Unmarshal(j.Meta, &in) != nil || in.Epoch <= 0 {
		return Job{}, ErrInvalidJob
	}
	if kind == KindCommit && !in.Receipt.valid() || kind == KindProject && in.LogSequence < 1 {
		return Job{}, ErrInvalidJob
	}
	job := Job{Kind: kind, OwnerID: j.Tenant, Epoch: in.Epoch, UploadID: in.UploadID, LogSequence: in.LogSequence}
	if kind == KindCommit {
		job.CommitReceipt = in.Receipt.receipt()
	}
	switch kind {
	case KindComplete:
		job.UploadID = j.Subject
	case KindRetain:
		day, err := time.Parse(time.DateOnly, j.Subject)
		if err != nil {
			return Job{}, ErrInvalidJob
		}
		job.RetentionAt = day
	case KindComputeFresh, KindComputeRecent, KindComputeDeep, KindProvider, KindCommit, KindProject:
		job.SegmentID = j.Subject
	}
	return job, nil
}

// UnwiredHandler is the inert skeleton for local compilation. It never acknowledges work.
// CLEANUP-NOTE: Remove when K6 and K7 provide actual handlers and K12 wires them.
type UnwiredHandler struct{}

// Work parks an accidentally routed job without performing any effects.
func (UnwiredHandler) Work(context.Context, *queue.Run) queue.Outcome {
	return queue.Fail(CauseUnwired)
}

// Exhausted leaves an accidentally routed exhausted job parked.
func (UnwiredHandler) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}
