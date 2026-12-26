package docstore

import (
	"context"
	"errors"
	"math"
	"slices"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// DeletedTimeMode says what to do with sound from a time the account's owner deleted.
type DeletedTimeMode string

// Off reads nothing. Count judges and only reports. On keeps the sound waiting.
const (
	DeletedTimeOff   DeletedTimeMode = "off"
	DeletedTimeCount DeletedTimeMode = "count"
	DeletedTimeOn    DeletedTimeMode = "on"
)

// ErrDeletedTimeMode names a setting that is none of the three.
var ErrDeletedTimeMode = errors.New("docstore: DELETED_TIME_MODE must be off, count or on")

// ParseDeletedTimeMode reads the setting. Empty is off.
func ParseDeletedTimeMode(raw string) (DeletedTimeMode, error) {
	switch mode := DeletedTimeMode(raw); mode {
	case "":
		return DeletedTimeOff, nil
	case DeletedTimeOff, DeletedTimeCount, DeletedTimeOn:
		return mode, nil
	default:
		return DeletedTimeOff, ErrDeletedTimeMode
	}
}

// DeletedTimeVerdict is what the rule says about one piece. This side never refuses a piece for good.
type DeletedTimeVerdict string

// Unreadable means that the stored time exists and cannot be understood.
const (
	DeletedTimeKeep       DeletedTimeVerdict = "keep"
	DeletedTimeHold       DeletedTimeVerdict = "hold"
	DeletedTimeUnreadable DeletedTimeVerdict = "unreadable"
)

// The Python twin is backend/config/deleted_time.py. Both run backend/tests/fixtures/deleted_time_cases.json.
const (
	maxStraddle = 2 * time.Minute
	unknownDate = 60 * 24 * time.Hour
)

type deletedSpan struct {
	deletedInterval
	setAt time.Time
}

func (r *DeletionReader) readsTime() bool {
	return r.Time == DeletedTimeCount || r.Time == DeletedTimeOn
}

// sendsTime is false for upload receipts and replays: they do not send sound anywhere.
func (r *DeletionReader) sendsTime(groups []DeletionBinding) bool {
	return r.readsTime() && slices.ContainsFunc(groups, func(b DeletionBinding) bool { return b.Send })
}

func (r *DeletionReader) timePath(uid string) (string, error) {
	ref, err := Doc("users", uid, "deletion_times", "current")
	return r.database + "/documents/" + ref.path, err
}

// TimeSet reports whether this owner deleted a period or everything. A failed read says yes, so that
// the caller leaves the decision to Python's upload door.
func (r *DeletionReader) TimeSet(ctx context.Context, live Live) bool {
	if !r.readsTime() {
		return false
	}
	path, err := r.timePath(live.Tenant())
	if err != nil {
		return true
	}
	docs := map[string]*pb.Document{}
	if err = r.read(ctx, []string{path}, docs); err != nil {
		return true
	}
	spans, err := parseDeletedTime(docs[path])
	return err != nil || len(spans) > 0
}

// outsideDeletedTime returns nil when these chunks may go on.
func (r *DeletionReader) outsideDeletedTime(doc *pb.Document, chunks []DeletionBinding) error {
	spans, err := parseDeletedTime(doc)
	if err == nil && len(spans) == 0 {
		return nil
	}
	verdict := DeletedTimeKeep
	for _, chunk := range chunks {
		if err != nil {
			verdict = DeletedTimeUnreadable
		} else if judgeDeletedTime(spans, chunk, r.Clock.Now()) == DeletedTimeHold {
			verdict = DeletedTimeHold
		}
	}
	if r.Judged != nil {
		r.Judged(r.Time, verdict)
	}
	switch {
	case r.Time == DeletedTimeCount || verdict == DeletedTimeKeep:
		return nil
	case verdict == DeletedTimeUnreadable:
		return ErrSpanUnknown
	default:
		return ErrSpanOverlap
	}
}

func parseDeletedTime(doc *pb.Document) ([]deletedSpan, error) {
	if doc == nil {
		return nil, nil
	}
	list := doc.Fields["spans"].GetArrayValue()
	if doc.Fields["version"].GetIntegerValue() != 1 || list == nil {
		return nil, ErrSpanUnknown
	}
	spans := make([]deletedSpan, 0, len(list.Values))
	for _, row := range list.Values {
		fields := row.GetMapValue().GetFields()
		end, e1 := spanTime(fields["end"])
		setAt, e2 := spanTime(fields["set_at"])
		var start time.Time
		var e3 error
		if raw := fields["start"]; raw != nil {
			if _, null := raw.ValueType.(*pb.Value_NullValue); !null {
				start, e3 = spanTime(raw)
			}
		}
		if e1 != nil || e2 != nil || e3 != nil || end.After(setAt) || !end.After(start) {
			return nil, ErrSpanUnknown
		}
		spans = append(spans, deletedSpan{deletedInterval{start, end}, setAt})
	}
	return spans, nil
}

func judgeDeletedTime(spans []deletedSpan, b DeletionBinding, now time.Time) DeletedTimeVerdict {
	if len(spans) == 0 {
		return DeletedTimeKeep
	}
	if b.Untrusted || b.Start <= 0 || b.End <= b.Start || math.IsInf(b.End, 0) {
		if slices.ContainsFunc(spans, func(s deletedSpan) bool { return now.Sub(s.setAt) < unknownDate }) {
			return DeletedTimeHold
		}
		return DeletedTimeKeep
	}
	start, end := captureInstant(b.Start), captureInstant(b.End)
	inside := insideDeleted(spans, start, end)
	if inside > maxStraddle || inside > 0 && inside == end.Sub(start) {
		return DeletedTimeHold
	}
	return DeletedTimeKeep
}

func insideDeleted(spans []deletedSpan, start, end time.Time) time.Duration {
	spans = slices.SortedFunc(slices.Values(spans), func(a, b deletedSpan) int { return a.start.Compare(b.start) })
	var inside time.Duration
	cursor := start
	for _, span := range spans {
		low, high := cursor, end
		if span.start.After(low) {
			low = span.start
		}
		if span.end.Before(high) {
			high = span.end
		}
		if high.After(low) {
			inside += high.Sub(low)
			cursor = high
		}
	}
	return inside
}
