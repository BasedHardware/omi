// Package errclassmaint runs the global S6 error-class sentinel as an ordered queue job.
package errclassmaint

import (
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// Kind is the queue kind and ordered lane.
	Kind = "error_class_sweep"
	// Tenant is the global system scope for the sentinel.
	Tenant = "system:" + Kind
	// Period is the Scheduler tick interval.
	Period = 15 * time.Minute
	// Format versions the tick metadata and receipt.
	Format = 1
	// StepSweep is where work begins or retries.
	StepSweep = "sweep"
	// StepSwept is the terminal step with a receipt.
	StepSwept = "swept"

	// CauseRejected marks unreadable or invalid stored tick metadata.
	CauseRejected queue.Cause = "error_class_rejected"
	// CauseStepFailed is the fallback for queue and receipt failures.
	CauseStepFailed queue.Cause = "error_class_step_failed"
	// CauseBaselineUnavailable retries a failed or conflicting Redis operation.
	CauseBaselineUnavailable queue.Cause = "error_class_baseline_unavailable"
)

// ErrInvalid indicates invalid configuration, an invalid tick or missing dependencies.
var ErrInvalid = errors.New("errclassmaint: invalid configuration or tick")

// Declaration registers the job with the queue.
func Declaration() queue.Kind {
	return queue.Kind{
		Name: Kind, Formats: []int{Format}, Steps: []string{StepSweep, StepSwept},
		Causes: []queue.Cause{CauseRejected, CauseStepFailed, CauseBaselineUnavailable},
	}
}

// Config bounds the logging work. Limit bounds page size, Examine bounds entries per
// pass, and Deadline bounds the full attempt. The page count is derived from the limits.
type Config struct {
	Limit, Examine int
	Deadline       time.Duration
}

// DefaultConfig returns the Python page and entry bounds and Scheduler deadline.
func DefaultConfig() Config {
	return Config{Limit: rules.MaxPage, Examine: rules.MaxEntries, Deadline: 10 * time.Minute}
}

func (c Config) valid() bool {
	return c.pages() > 0 && c.Deadline > 0 && c.Deadline <= DefaultConfig().Deadline
}

func (c Config) pages() int { return rules.PageBudget(c.Limit, c.Examine) }

type input struct {
	Tick time.Time `json:"tick"`
}

func tickValid(tick time.Time) bool { return !tick.IsZero() && tick.Equal(tick.Truncate(Period)) }

// NewJob accepts an already resolved Scheduler tick from the shared maintd tick helper.
func NewJob(tick time.Time) (queue.NewJob, error) {
	if !tickValid(tick) {
		return queue.NewJob{}, ErrInvalid
	}
	tick = tick.UTC()
	meta, err := json.Marshal(input{Tick: tick})
	if err != nil {
		return queue.NewJob{}, ErrInvalid
	}
	subject := tick.Format(time.RFC3339)
	lane := Kind
	return queue.NewJob{
		Key: Kind + ":" + subject, Tenant: Tenant, Kind: Kind, Format: Format, Subject: subject,
		OrderKey: &lane, OrderAt: tick, Step: StepSweep, Meta: meta,
	}, nil
}

// Stop is the bounded reason a Logging pass could not read its entire window.
type Stop string

const (
	// StopEntries means the entry budget ran out.
	StopEntries Stop = "entries"
	// StopPages means the page budget ran out, including empty pages.
	StopPages Stop = "pages"
	// StopDeadline means the read's deadline elapsed.
	StopDeadline Stop = "deadline"
	// StopPermission means the viewer could not read the Logging project.
	StopPermission Stop = "permission_denied"
	// StopRead means a transport, response or decoding failure.
	StopRead Stop = "read_error"
)

func (s Stop) valid() bool {
	switch s {
	case "", StopPermission, StopRead, StopDeadline, StopPages, StopEntries:
		return true
	}
	return false
}

// SweepOutcome matches the Python dead-man metric labels.
type SweepOutcome string

const (
	// SweepOK means both reads and the Redis update completed.
	SweepOK SweepOutcome = "ok"
	// SweepTruncated means at least one read budget stopped a pass.
	SweepTruncated SweepOutcome = "truncated"
	// SweepDenied means at least one read was denied.
	SweepDenied SweepOutcome = "permission_denied"
	// SweepError means the sweep failed with another error.
	SweepError SweepOutcome = "error"
)

// PassReceipt describes how much of a Logging pass was examined.
type PassReceipt struct {
	Examined  int  `json:"examined"`
	Exhausted bool `json:"exhausted"`
	Stop      Stop `json:"stop_reason,omitempty"`
}

// Receipt is the bounded run summary. It contains sanitized firings and counts only.
type Receipt struct {
	Tick           time.Time            `json:"tick"`
	Now            time.Time            `json:"now"`
	FinishedAt     time.Time            `json:"finished_at"`
	Outcome        SweepOutcome         `json:"outcome"`
	Passes         map[Pass]PassReceipt `json:"passes"`
	FirestoreReads int                  `json:"firestore_reads"`
	LogEntries     int                  `json:"log_entries"`
	RedisOps       int                  `json:"redis_ops"`
	Classes        int                  `json:"classes"`
	Fired          []rules.Alert        `json:"fired"`
}

// Stored decodes a receipt for the host to report.
func Stored(checkpoint json.RawMessage) (Receipt, bool) {
	var receipt Receipt
	if err := json.Unmarshal(checkpoint, &receipt); err != nil || !tickValid(receipt.Tick) || receipt.Now.IsZero() {
		return Receipt{}, false
	}
	// Never publish a foreign metric label or clear gauges from a partial read.
	if len(receipt.Passes) != 2 {
		return Receipt{}, false
	}
	outcome := SweepOK
	for _, pass := range []Pass{MainPass, WarningPass} {
		row, ok := receipt.Passes[pass]
		if !ok || !row.Stop.valid() || row.Exhausted != (row.Stop == "") {
			return Receipt{}, false
		}
		outcome = sweepOutcome(outcome, row.Stop)
	}
	// A baseline failure is the only error after two complete reads.
	baselineFailed := outcome == SweepOK && receipt.Outcome == SweepError
	if receipt.Outcome != outcome && !baselineFailed {
		return Receipt{}, false
	}
	if receipt.Outcome != SweepOK && len(receipt.Fired) > 0 {
		return Receipt{}, false
	}
	return receipt, true
}
