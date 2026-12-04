package rules

import (
	"slices"
	"strconv"
	"time"
)

// UsageBoundary is a cumulative charge and its durable commit time.
// A zero time represents a legacy charge whose age cannot safely be inferred.
type UsageBoundary struct {
	Seconds float64
	At      time.Time
}

// UsageInput carries the ledger accounting snapshot and proposed speech total.
// For a partial, dispatch the returned fair-use steps after the ledger commit.
type UsageInput struct {
	ContentID        string
	SpeechSeconds    float64
	PriorCharge      float64
	Boundaries       []UsageBoundary
	PartialLedger    bool
	Completed        bool
	UsageCommitted   bool
	SourceDeleted    bool
	ReplayPartial    bool
	RetentionSeconds float64
	Now              time.Time
}

// SpeechStep is the idempotent fair-use call for one cumulative usage boundary.
type SpeechStep struct {
	OnceKey      string
	Milliseconds int64
}

// UsageDecision carries atomic billing writes and repeatable fair-use steps.
type UsageDecision struct {
	Commit        bool
	BilledSeconds int64
	Boundaries    []UsageBoundary
	FairUse       []SpeechStep
}

// SettleUsage ports projection.py:380-426,823-830,874-879,
// batch_pipeline_projection.py:782-804,1491-1526,1637-1640 and
// batch_pipeline_projection_usage.py:26-45. The caller rechecks the accounting
// snapshot in the write transaction before committing its receipt and usage.
func SettleUsage(in UsageInput) UsageDecision {
	if in.Completed || in.SourceDeleted || !validUsageSeconds(in.SpeechSeconds) ||
		in.PartialLedger && !validUsageSeconds(in.PriorCharge) {
		return UsageDecision{}
	}
	var prior float64
	var boundaries []UsageBoundary
	if in.PartialLedger {
		prior = in.PriorCharge
		boundaries = slices.Clone(in.Boundaries)
		if len(boundaries) == 0 && prior > 0 {
			boundaries = []UsageBoundary{{Seconds: prior}}
		}
	}
	out := UsageDecision{Commit: !in.ReplayPartial && (!in.UsageCommitted || in.PartialLedger)}
	if out.Commit {
		out.BilledSeconds = max(0, int64(in.SpeechSeconds)-int64(prior))
	}
	last := prior
	if len(boundaries) > 0 {
		last = boundaries[len(boundaries)-1].Seconds
	}
	if !in.ReplayPartial && in.SpeechSeconds > last {
		boundaries = append(boundaries, UsageBoundary{Seconds: in.SpeechSeconds, At: in.Now})
	}
	out.Boundaries = boundaries
	out.FairUse = fairUseSteps(in, boundaries)
	return out
}

// Python truncates timestamps at each endpoint before subtracting.
// projection.py:380-415.
func fairUseSteps(in UsageInput, boundaries []UsageBoundary) []SpeechStep {
	window := max(0, in.RetentionSeconds-2*86400)
	var steps []SpeechStep
	var previous float64
	for _, boundary := range boundaries {
		if !validUsageSeconds(boundary.Seconds) {
			return nil
		}
		if boundary.Seconds > previous && !boundary.At.IsZero() && in.Now.Sub(boundary.At).Seconds() <= window {
			before := int64(previous * 1000)
			key := in.ContentID
			if previous != 0 {
				key += ":" + strconv.FormatInt(before, 10)
			}
			steps = append(steps, SpeechStep{OnceKey: key, Milliseconds: int64(boundary.Seconds*1000) - before})
		}
		previous = boundary.Seconds
	}
	return steps
}

func validUsageSeconds(seconds float64) bool {
	return finiteNonnegative(seconds) && seconds < (1<<63)/1000.0
}
