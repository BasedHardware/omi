// Package rules contains deterministic session selection and publication rules.
package rules

import (
	"cmp"
	"slices"
	"time"
)

const (
	// QuietPeriod is the debounce interval after the newest result.
	QuietPeriod = 10 * time.Second
	// MaxDirty limits how long a session can remain dirty before a flush is due.
	MaxDirty = 60 * time.Second
	// SummaryIdle is the quiet interval before a session is eligible for summary.
	SummaryIdle = 10 * time.Minute
)

// CaptureRange describes the immutable ID and expanding bounds of a session.
type CaptureRange struct {
	ID         string
	Start, End float64
}

// SelectSession picks the nearest compatible session. A bridging chunk picks
// one stable target and never reassigns already acknowledged chunks.
func SelectSession(start, end, gap float64, candidates []CaptureRange) string {
	var best string
	bestDistance := gap
	for _, c := range candidates {
		distance := max(0, c.Start-end, start-c.End)
		if distance <= gap && (best == "" || distance < bestDistance || distance == bestDistance && c.ID < best) {
			best, bestDistance = c.ID, distance
		}
	}
	return best
}

// FlushDecision describes whether a dirty session is due for publication.
type FlushDecision struct {
	At  time.Time
	Due bool
}

// Flush decides when a dirty session should publish.
func Flush(now, dirtySince, lastResult time.Time) FlushDecision {
	if dirtySince.IsZero() {
		return FlushDecision{}
	}
	at := dirtySince.Add(MaxDirty)
	if quiet := lastResult.Add(QuietPeriod); !lastResult.IsZero() && quiet.Before(at) {
		at = quiet
	}
	return FlushDecision{At: at, Due: !now.Before(at)}
}

// Captured pairs a value with its capture time and stable key.
type Captured[T any] struct {
	Key   string
	Start float64
	Value T
}

// Rebuild returns a new slice in capture order, breaking equal clocks by key.
func Rebuild[T any](chunks []Captured[T]) []T {
	sorted := slices.Clone(chunks)
	slices.SortFunc(sorted, func(a, b Captured[T]) int {
		if order := cmp.Compare(a.Start, b.Start); order != 0 {
			return order
		}
		return cmp.Compare(a.Key, b.Key)
	})
	out := make([]T, len(sorted))
	for i, chunk := range sorted {
		out[i] = chunk.Value
	}
	return out
}
