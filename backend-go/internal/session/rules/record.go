package rules

import (
	"cmp"
	"math"
	"slices"
	"time"
)

// MaxRecordRanges bounds the ranges one session keeps.
const MaxRecordRanges = 256

// rangeSlack tolerates one sample at 16 kHz when a unit ends on its range edge.
const rangeSlack = 1.0 / 16000

// RecordRange is a sealed interval of a recording on the capture clock.
// Revision is the record upload revision whose seal covered the interval.
type RecordRange struct {
	Start    float64 `json:"start"`
	End      float64 `json:"end"`
	Revision int64   `json:"revision"`
}

func (r RecordRange) valid() bool {
	return !math.IsNaN(r.Start) && !math.IsNaN(r.End) && math.Abs(r.Start) < 1e11 && math.Abs(r.End) < 1e11 &&
		r.End > r.Start && r.Revision > 0
}

func compareRange(a, b RecordRange) int {
	return cmp.Or(cmp.Compare(a.Start, b.Start), cmp.Compare(a.End, b.End), cmp.Compare(a.Revision, b.Revision))
}

// MergeRanges returns the union of two range lists in capture order without
// exact duplicates. Ranges of one revision partition its seal and must not
// overlap; a later revision may cover an earlier one after a resumed capture.
func MergeRanges(existing, offered []RecordRange) ([]RecordRange, bool) {
	out := slices.Concat(existing, offered)
	for _, r := range out {
		if !r.valid() {
			return nil, false
		}
	}
	slices.SortFunc(out, compareRange)
	out = slices.Compact(out)
	if len(out) > MaxRecordRanges {
		return nil, false
	}
	for i, r := range out {
		for _, later := range out[i+1:] {
			if later.Start >= r.End {
				break
			}
			if later.Revision == r.Revision {
				return nil, false
			}
		}
	}
	return out, true
}

// Covered reports whether one range holds the whole capture interval.
func Covered(ranges []RecordRange, start, end float64) bool {
	return slices.ContainsFunc(ranges, func(r RecordRange) bool {
		return start >= r.Start-rangeSlack && end <= r.End+rangeSlack
	})
}

// Publish decides when a dirty session publishes. A finished session whose
// compute has drained is due at once: no later result can arrive to debounce.
func Publish(now, dirtySince, lastResult time.Time, finished, drained bool) FlushDecision {
	if finished && drained && !dirtySince.IsZero() {
		return FlushDecision{At: dirtySince, Due: true}
	}
	return Flush(now, dirtySince, lastResult)
}

// SummaryDue reports whether a published, drained session may summarize. A
// recording whose Finish promotion published summarizes at once; any other
// session waits SummaryIdle after its last chunk.
func SummaryDue(now, lastChunk time.Time, finished bool) bool {
	return finished || !lastChunk.Add(SummaryIdle).After(now)
}

// CompleteRecord requires a one-to-one ordered manifest for a streamed seal.
func CompleteRecord(ranges []RecordRange, revision int64, parts int) bool {
	if parts < 1 || parts > 128 || len(ranges) != parts {
		return false
	}
	for i, r := range ranges {
		if !r.valid() || r.Revision != revision || r.End-r.Start > 1800+rangeSlack || i > 0 && ranges[i-1].End > r.Start {
			return false
		}
	}
	return true
}
