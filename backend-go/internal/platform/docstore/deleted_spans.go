package docstore

import (
	"errors"
	"math"
	"slices"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// DeletionBinding holds the possible card IDs and absolute capture bounds
// of a single chunk. Two chunks of one conversation can have different cuts.
type DeletionBinding struct {
	IDs        []string
	Start, End float64
	Untrusted  bool
	spans      []*pb.Value
}

// A mixed or unreadable interval must wait without sending any audio.
var (
	ErrSpanOverlap = errors.New("docstore: partial audio deletion")
	ErrSpanUnknown = errors.New("docstore: unclear audio deletion bounds")
)

type deletedInterval struct{ start, end time.Time }

func spanTime(v *pb.Value) (time.Time, error) {
	if ts := v.GetTimestampValue(); ts != nil && ts.IsValid() {
		return ts.AsTime(), nil
	}
	t, err := time.Parse(time.RFC3339Nano, v.GetStringValue())
	if err != nil {
		return time.Time{}, ErrSpanUnknown
	}
	return t, nil
}

// Match the microsecond precision used when projecting the capture timeline.
func captureInstant(seconds float64) time.Time {
	whole, frac := math.Modf(seconds)
	return time.Unix(int64(whole), int64(math.Round(frac*1e6))*1000).UTC()
}

func (b *DeletionBinding) covered() (bool, error) {
	var cuts []deletedInterval
	for _, value := range b.spans {
		if _, null := value.ValueType.(*pb.Value_NullValue); null {
			continue
		}
		list := value.GetArrayValue()
		if list == nil {
			return false, ErrSpanUnknown
		}
		for _, row := range list.Values {
			fields := row.GetMapValue().GetFields()
			start, e1 := spanTime(fields["start"])
			end, e2 := spanTime(fields["end"])
			if e1 != nil || e2 != nil || !end.After(start) || b.Untrusted {
				return false, ErrSpanUnknown
			}
			cuts = append(cuts, deletedInterval{start, end})
		}
	}
	if len(cuts) == 0 {
		return false, nil
	}
	return coveredBy(captureInstant(b.Start), captureInstant(b.End), cuts)
}

// The chunk and all cuts are half-open. Touching an endpoint is harmless.
func coveredBy(start, end time.Time, cuts []deletedInterval) (bool, error) {
	if !end.After(start) {
		return false, ErrSpanUnknown
	}
	slices.SortFunc(cuts, func(a, b deletedInterval) int { return a.start.Compare(b.start) })
	cursor := start
	for _, cut := range cuts {
		if !cut.end.After(cursor) || !cut.start.Before(end) {
			continue
		}
		if cut.start.After(cursor) {
			return false, ErrSpanOverlap
		}
		cursor = cut.end
		if !cursor.Before(end) {
			return true, nil
		}
	}
	if cursor.After(start) {
		return false, ErrSpanOverlap
	}
	return false, nil
}
