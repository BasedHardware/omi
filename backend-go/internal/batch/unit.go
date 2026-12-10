// Package batch defines the batch GPU worker wire.
package batch

import (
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
)

// Steps are durable queue markers. Speech and compute are also operation names.
const (
	StepCompute = "compute"
	StepSettled = "settled"
)

// Causes emitted by the family before adapter causes are added.
const (
	CauseInvalidJob queue.Cause = "batch_invalid_job"
)

// Kinds lists the family kinds in declaration order, with fresh compute first.
func Kinds() []Kind {
	return []Kind{KindComputeFresh, KindComputeRecent, KindComputeDeep}
}

func (k Kind) declaration() (prefix, step string, paid bool) {
	switch k {
	case KindComputeFresh, KindComputeRecent, KindComputeDeep:
		return "bc:", StepCompute, true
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
				CauseInvalidJob,
			}, adapterCauses),
		})
	}
	return result
}

// Job describes one queue obligation. Keys are stable across retries and include
// the epoch so an old owner's retained job or key tombstone cannot bind a new epoch.
type Job struct {
	Kind            Kind
	OwnerID         string
	Epoch           int64
	SegmentID       string
	Initializing    bool
	FundingExempt   bool
	CustodyDeadline time.Time
	AudioDuration   time.Duration
	RunAt           time.Time
}

type jobInput struct {
	Epoch int64 `json:"epoch"`
}

// ErrInvalidJob indicates an invalid batch job description.
var ErrInvalidJob = errors.New("batch: invalid job")

// NewJob encodes a GPU queue identity.
func NewJob(job Job) (queue.NewJob, error) {
	prefix, step, _ := job.Kind.declaration()
	subject := job.SegmentID
	if prefix == "" || job.OwnerID == "" || job.Epoch <= 0 || subject == "" {
		return queue.NewJob{}, ErrInvalidJob
	}
	in := jobInput{Epoch: job.Epoch}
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
	return Job{Kind: kind, OwnerID: j.Tenant, Epoch: in.Epoch, SegmentID: j.Subject}, nil
}
