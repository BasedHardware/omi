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

// DeletedTimeVerdict is what the rule says about one piece. Old sound waits, it is never refused for good.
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
	clockSkew   = 5 * time.Minute
	countLimit  = 3 * time.Second
	unknownDate = 60 * 24 * time.Hour
)

type deletedSpan struct {
	deletedInterval
	setAt time.Time
}

// sends is false for upload receipts and replays: they do not send sound anywhere.
func sends(groups []DeletionBinding) bool {
	return slices.ContainsFunc(groups, func(b DeletionBinding) bool { return b.Send })
}

func (r *DeletionReader) holdsTime(groups []DeletionBinding) bool {
	return r.Time == DeletedTimeOn && sends(groups)
}

// countTime judges apart from the send it came with: the send has its answer already and never waits.
// One count runs at a time and the others are dropped, so a slow read costs only counts.
func (r *DeletionReader) countTime(ctx context.Context, uid string, groups []DeletionBinding) {
	if !r.counting.CompareAndSwap(false, true) {
		return
	}
	groups = slices.Clone(groups)
	go func() {
		defer r.counting.Store(false)
		read, cancel := context.WithTimeout(context.WithoutCancel(ctx), countLimit)
		defer cancel()
		path, err := r.timePath(uid)
		if err != nil {
			return
		}
		docs := map[string]*pb.Document{}
		if err = r.read(read, []string{path}, docs); err != nil {
			r.judged(DeletedTimeCount, DeletedTimeUnreadable)
			return
		}
		r.judged(DeletedTimeCount, r.judge(docs[path], groups))
	}()
}

func (r *DeletionReader) judged(mode DeletedTimeMode, verdict DeletedTimeVerdict) {
	if r.Judged != nil && verdict != "" {
		r.Judged(mode, verdict)
	}
}

func (r *DeletionReader) timePath(uid string) (string, error) {
	ref, err := Doc("users", uid, "deletion_times", "current")
	return r.database + "/documents/" + ref.path, err
}

// TimeSet reports whether this owner deleted a period or everything. A failed read says yes, so that
// the caller leaves the decision to Python's upload door. It reads nothing unless the time is acted on.
func (r *DeletionReader) TimeSet(ctx context.Context, live Live) bool {
	if r.Time != DeletedTimeOn {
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
	spans, err := parseDeletedTime(docs[path], r.Clock.Now())
	return err != nil || len(spans) > 0
}

// outsideDeletedTime returns nil when these chunks may go on.
func (r *DeletionReader) outsideDeletedTime(doc *pb.Document, chunks []DeletionBinding) error {
	verdict := r.judge(doc, chunks)
	r.judged(DeletedTimeOn, verdict)
	switch verdict {
	case DeletedTimeHold:
		return ErrSpanOverlap
	case DeletedTimeUnreadable:
		return ErrSpanUnknown
	case DeletedTimeKeep:
	}
	return nil
}

// judge answers for all chunks together: one that must wait keeps the others. Empty means no deleted time.
func (r *DeletionReader) judge(doc *pb.Document, chunks []DeletionBinding) DeletedTimeVerdict {
	now := r.Clock.Now()
	spans, err := parseDeletedTime(doc, now)
	switch {
	case err != nil:
		return DeletedTimeUnreadable
	case len(spans) == 0:
		return ""
	case slices.ContainsFunc(chunks, func(b DeletionBinding) bool { return judgeDeletedTime(spans, b, now) == DeletedTimeHold }):
		return DeletedTimeHold
	default:
		return DeletedTimeKeep
	}
}

// deletedTimeStamp takes only a stored timestamp, as Python does. A date in words is a damaged entry.
func deletedTimeStamp(v *pb.Value) (time.Time, error) {
	if ts := v.GetTimestampValue(); ts != nil && ts.IsValid() {
		return ts.AsTime(), nil
	}
	return time.Time{}, ErrSpanUnknown
}

func parseDeletedTime(doc *pb.Document, now time.Time) ([]deletedSpan, error) {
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
		end, e1 := deletedTimeStamp(fields["end"])
		setAt, e2 := deletedTimeStamp(fields["set_at"])
		var start time.Time
		var e3 error
		// Only an explicit null means "everything before". A missing start is a damaged entry.
		if raw := fields["start"]; raw == nil {
			e3 = ErrSpanUnknown
		} else if _, null := raw.ValueType.(*pb.Value_NullValue); !null {
			start, e3 = deletedTimeStamp(raw)
		}
		if e1 != nil || e2 != nil || e3 != nil || end.After(setAt) || !end.After(start) || setAt.After(now.Add(clockSkew)) {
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
