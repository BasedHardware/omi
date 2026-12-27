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
	// Unproven says that its sender does not mark the times it guesses. Only a deleted time looks at it.
	Unproven   bool
	Unreadable bool // the account could not be read when the operator row was written
	// Arrived is when an upload came in, zero for what the server recorded itself. Only a deleted time looks at it.
	Arrived time.Time
	// Key and Device name the chunk for the person who looks at what waits.
	Key, Device string
	// Stored is when the chunk's copy was written, zero if unknown. Storage deletes a copy by that age.
	Stored time.Time
	// Send also refuses speech of a deleted card that is not cut yet.
	Send                  bool
	spans, blocks, claims []*pb.Value
}

// A mixed or unreadable interval must wait without sending any audio.
var (
	ErrSpanOverlap = errors.New("docstore: partial audio deletion")
	ErrSpanUnknown = errors.New("docstore: unclear audio deletion bounds")
	ErrSendBlocked = errors.New("docstore: audio deletion still owed")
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

// ownedInterval is one row of a recording's deleted_spans, send_blocked_spans or claims.
type ownedInterval struct {
	deletedInterval
	card  string
	known bool
}

func ownedIntervals(values []*pb.Value) ([]ownedInterval, error) {
	var rows []ownedInterval
	for _, value := range values {
		if _, null := value.ValueType.(*pb.Value_NullValue); null {
			continue
		}
		list := value.GetArrayValue()
		if list == nil {
			return nil, ErrSpanUnknown
		}
		for _, row := range list.Values {
			fields := row.GetMapValue().GetFields()
			start, e1 := spanTime(fields["start"])
			end, e2 := spanTime(fields["end"])
			// A line can start and end at one instant. That says nothing about audio elsewhere.
			known := e1 == nil && e2 == nil && !end.Before(start)
			rows = append(rows, ownedInterval{deletedInterval{start, end}, fields["conversation_id"].GetStringValue(), known})
		}
	}
	return rows, nil
}

func (b *DeletionBinding) covered() (bool, error) {
	rows, err := ownedIntervals(b.spans)
	if err != nil || len(rows) == 0 {
		return false, err
	}
	var cuts []deletedInterval
	for _, row := range rows {
		if !row.known || b.Untrusted {
			return false, ErrSpanUnknown
		}
		cuts = append(cuts, row.deletedInterval)
	}
	return coveredBy(captureInstant(b.Start), captureInstant(b.End), cuts)
}

// near returns the rows that may hold this chunk. Bounds that cannot be compared count.
func (b *DeletionBinding) near(values []*pb.Value) ([]ownedInterval, error) {
	rows, err := ownedIntervals(values)
	start, end := captureInstant(b.Start), captureInstant(b.End)
	return slices.DeleteFunc(rows, func(row ownedInterval) bool {
		return row.known && !b.Untrusted && (!row.end.After(start) || !row.start.Before(end))
	}), err
}

// blocked reports a deleted interval inside the chunk that no live card's claim holds.
func (b *DeletionBinding) blocked(deleted, live []ownedInterval) bool {
	start, end := captureInstant(b.Start), captureInstant(b.End)
	var kept []deletedInterval
	for _, row := range live {
		if row.known {
			kept = append(kept, row.deletedInterval)
		}
	}
	for _, row := range deleted {
		if !row.known || b.Untrusted {
			return true
		}
		from, to := row.start, row.end
		if from.Before(start) {
			from = start
		}
		if to.After(end) {
			to = end
		}
		if held, err := coveredBy(from, to, kept); err != nil || !held {
			return true
		}
	}
	return false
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
