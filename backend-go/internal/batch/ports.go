package batch

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
)

// PullRequest bounds a remote pull. Limits are enforced before claims, so an
// ineligible row does not spend an attempt or block an eligible tenant.
type PullRequest struct {
	Limit          int
	BackfillSlots  int
	MaxItemSeconds float64
	Wait           time.Duration
}

// ExternalLease is a reservation delivered to a GPU pod. Token is a fence,
// and LeasedUntil comes from the database clock.
type ExternalLease struct {
	// FirstGPUCheck is present only on the trusted client's first pre-dispatch check.
	FirstGPUCheck bool
	Key           UnitKey
	JobKey        string
	Token         int64
	Attempt       int
	LeasedUntil   time.Time
}

// ComputeLease is the worker's immutable input and the scope of one claim.
type ComputeLease struct {
	Lease     ExternalLease
	Unit      Unit
	Operation string
}

// ComputeGrant is the per-lease spend decision. A denied grant may name a
// bounded policy reason and a delay. An empty reason is an unevaluated refusal.
type ComputeGrant struct {
	Allowed     bool
	Reason      string
	RetryAfter  time.Duration
	UsagePeriod string
}

// Settlement carries a worker report. The server derives the outcome from
// authoritative lease state and policy.
type Settlement struct {
	Lease            ExternalLease
	Action           rules.ComputeAction
	Result           *ResultReceipt
	Evidence         rules.ComputeEvidence
	RetryAfter       time.Duration
	HeldReason       string
	AdmissionRefused bool
}

// SettlementReceipt records the accepted disposition. Changed is true only
// for the first committed transition.
type SettlementReceipt struct {
	Disposition rules.ComputeDisposition
	Changed     bool
}
