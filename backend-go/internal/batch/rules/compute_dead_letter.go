package rules

import "time"

// ComputeDeadCause names the retained shapes relevant to compute redrive.
type ComputeDeadCause string

// Retained dead-letter causes.
const (
	DeadRecordBarrier   ComputeDeadCause = "record_barrier_aged"
	DeadRecordAdmission ComputeDeadCause = "record_admission_aged"
	DeadDormantGPU      ComputeDeadCause = "held_expired"
	DeadStagingInput    ComputeDeadCause = "input_expiring"
)

// ComputeInputLeg identifies how a retained staging input is eligible for expiry.
type ComputeInputLeg string

// Staging input legs owned by compute.
const (
	StagingGPU       ComputeInputLeg = "gpu"
	StagingAllowance ComputeInputLeg = "allowance"
)

// Custody windows from config/batch_pipeline.py:36–37 and
// config/batch_pipeline_retention.py:3–6.
const (
	ComputeHeldWindow     = 7 * 24 * time.Hour
	ComputeInputWindow    = 59 * 24 * time.Hour
	RecordAdmissionWindow = time.Hour
)

// ComputeHeldRow is the CAS observation for B16. AuthorityChecked affirms the
// exact content owner, engine and privacy scope in this transaction. DormantGPU
// affirms a worker_failed quarantine or its retained form, with the correct
// merge marker, no live lease, no result and no active recovery intent
// (scheduler.py:1324–1359). An ambiguous paid attempt never qualifies.
type ComputeHeldRow struct {
	State                 UnitState
	Cause                 ComputeDeadCause
	InputLeg              ComputeInputLeg
	AuthorityChecked      bool
	PrivacyRevoked        bool
	AmbiguousPaid         bool
	DormantGPU            bool
	AllowanceStaging      bool
	AgeDeleted            bool // audio is under session-staging/, the only prefix with an age Delete
	HeldDeadline          *time.Time
	StagedAt              time.Time
	HeldExpiredAt         time.Time
	RetainedDigestChanged bool
}

// ComputeExpiryDecision either stamps a deadline, assigns a retained cause, or leaves the row held.
type ComputeExpiryDecision struct {
	Cause           ComputeDeadCause
	StampDeadlineAt *time.Time
	MergePending    bool
}

// DecideHeldExpiry first evaluates staging-input urgency, then ordinary
// dormant GPU expiry. Legacy holds without a deadline receive a full window.
// Invalid stored clocks must be passed as a non-nil zero deadline so they
// cannot authorize expiry. The caller uses the verified current staging
// clock or the valid legacy enqueue clock, never object metadata. A kept input
// (AgeDeleted false) never expires by age.
// held_dead_letter.py:53–84; database/batch_pipeline_quarantine_recovery.py:120–130,722–817;
// input_retention.py:19–38,62–95. Retained custody is unchanged by the decision.
func DecideHeldExpiry(row ComputeHeldRow, now time.Time, expiryEnabled, stagingEnabled bool) ComputeExpiryDecision {
	if !expiryEnabled || !row.authorized() {
		return ComputeExpiryDecision{}
	}
	gpu := row.State == Held && row.DormantGPU
	if stagingEnabled && row.AgeDeleted && !row.StagedAt.IsZero() && !now.Before(row.StagedAt.Add(ComputeInputWindow)) &&
		((gpu && row.InputLeg == StagingGPU) || (row.AllowanceStaging && row.InputLeg == StagingAllowance)) {
		return ComputeExpiryDecision{Cause: DeadStagingInput, MergePending: gpu}
	}
	if !gpu {
		return ComputeExpiryDecision{}
	}
	if row.HeldDeadline == nil {
		deadline := now.Add(ComputeHeldWindow)
		return ComputeExpiryDecision{StampDeadlineAt: &deadline}
	}
	if !row.HeldDeadline.IsZero() && !now.Before(*row.HeldDeadline) {
		return ComputeExpiryDecision{Cause: DeadDormantGPU, MergePending: true}
	}
	return ComputeExpiryDecision{}
}

// RecordAdmissionExpiry settles a due record at its persisted or enqueue deadline. After
// an unsuccessful attempt, only the owner of the current drain lease can
// establish a deadline. For a partial coordinator, the first failed poll
// starts the window and a successful poll clears it.
func RecordAdmissionExpiry(now, enqueuedAt time.Time, deadline *time.Time, enabled, canStamp, partial bool) ComputeExpiryDecision {
	if !enabled {
		return ComputeExpiryDecision{}
	}
	if deadline != nil && !deadline.IsZero() {
		if !now.Before(*deadline) {
			return ComputeExpiryDecision{Cause: DeadRecordAdmission}
		}
		return ComputeExpiryDecision{}
	}
	stamp := now.Add(RecordAdmissionWindow)
	if !partial && !enqueuedAt.IsZero() && !enqueuedAt.After(now) {
		stamp = enqueuedAt.Add(RecordAdmissionWindow)
		if !now.Before(stamp) {
			return ComputeExpiryDecision{Cause: DeadRecordAdmission, StampDeadlineAt: &stamp}
		}
	}
	if canStamp {
		return ComputeExpiryDecision{StampDeadlineAt: &stamp}
	}
	return ComputeExpiryDecision{}
}

// ComputeRedriveAction identifies the caller’s sanctioned redrive path.
type ComputeRedriveAction string

// Redrive actions distinguished by their custody proof.
const (
	RedriveRecordBarrier ComputeRedriveAction = "record"
	RedriveDormantGPU    ComputeRedriveAction = "dormant_gpu"
	RedriveNightlyGPU    ComputeRedriveAction = "nightly_gpu"
	RedriveStagingGPU    ComputeRedriveAction = "staging_gpu"
	RedriveStagingGrant  ComputeRedriveAction = "staging_allowance"
)

// ComputeRedriveRequest carries action-specific proof. NightlyBefore is the
// current UTC midnight. StagingRepairChecked means the expected row and its
// replacement audio were rechecked. AllowanceAuthorized also requires the
// current allowance check for the same owner.
type ComputeRedriveRequest struct {
	Action               ComputeRedriveAction
	NightlyBefore        time.Time
	StagingRepairChecked bool
	AllowanceAuthorized  bool
}

// CanRedriveCompute gates the sanctioned B16 paths by cause and authority.
// database/batch_pipeline_record_dead_letter.py:8–26;
// database/batch_pipeline_quarantine_recovery.py:132–203;
// scheduler.py:1324–1359,1382–1402; held_dead_letter.py:125–144.
func CanRedriveCompute(row ComputeHeldRow, request ComputeRedriveRequest) bool {
	if !row.authorized() || row.State != Dead {
		return false
	}
	switch request.Action {
	case RedriveRecordBarrier:
		return row.Cause == DeadRecordBarrier || row.Cause == DeadRecordAdmission
	case RedriveDormantGPU:
		return row.Cause == DeadDormantGPU && row.DormantGPU
	case RedriveNightlyGPU:
		return row.Cause == DeadDormantGPU && row.DormantGPU && !row.RetainedDigestChanged &&
			!row.HeldExpiredAt.IsZero() && row.HeldExpiredAt.Before(request.NightlyBefore)
	case RedriveStagingGPU:
		return row.Cause == DeadStagingInput && row.InputLeg == StagingGPU && row.DormantGPU &&
			request.StagingRepairChecked
	case RedriveStagingGrant:
		return row.Cause == DeadStagingInput && row.InputLeg == StagingAllowance && row.AllowanceStaging &&
			request.AllowanceAuthorized
	default:
		return false
	}
}

func (row ComputeHeldRow) authorized() bool {
	return row.AuthorityChecked && !row.PrivacyRevoked && !row.AmbiguousPaid
}
