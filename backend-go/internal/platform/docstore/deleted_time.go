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

// Off reads nothing. On keeps the sound waiting.
const (
	DeletedTimeOff DeletedTimeMode = "off"
	DeletedTimeOn  DeletedTimeMode = "on"
)

// ErrDeletedTimeMode names a setting that is neither of the two.
var ErrDeletedTimeMode = errors.New("docstore: DELETED_TIME_ENABLED must be off or on")

// ParseDeletedTimeMode reads the setting. Empty is off.
func ParseDeletedTimeMode(raw string) (DeletedTimeMode, error) {
	switch mode := DeletedTimeMode(raw); mode {
	case "":
		return DeletedTimeOff, nil
	case DeletedTimeOff, DeletedTimeOn:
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
const clockSkew = 5 * time.Minute

// An upload waits no longer than this for the time. Python, which knows the few accounts that have one, then decides.
const deletedTimeWait = 500 * time.Millisecond

// sends is false for upload receipts and replays: they do not send sound anywhere.
func sends(groups []DeletionBinding) bool {
	return slices.ContainsFunc(groups, func(b DeletionBinding) bool { return b.Send })
}

func (r *DeletionReader) holdsTime(groups []DeletionBinding) bool {
	return r.Time == DeletedTimeOn && sends(groups)
}

func (r *DeletionReader) judged(verdict DeletedTimeVerdict) {
	if r.Judged != nil && verdict != "" {
		r.Judged(verdict)
	}
}

func (r *DeletionReader) timePath(uid string) (string, error) {
	ref, err := Doc("users", uid, "deletion_times", "current")
	return r.database + "/documents/" + ref.path, err
}

// TimeSet reports whether this owner deleted a period or everything. A failed read says yes, and so does an
// answer that leaves the document out, so that the caller leaves the decision to Python's upload door.
// It reads nothing unless the time is acted on.
func (r *DeletionReader) TimeSet(ctx context.Context, live Live) bool {
	if r.Time != DeletedTimeOn {
		return false
	}
	path, err := r.timePath(live.Tenant())
	if err != nil {
		return true
	}
	ctx, stop := context.WithTimeout(ctx, deletedTimeWait)
	defer stop()
	docs := map[string]*pb.Document{}
	if err = r.read(ctx, []string{path}, docs, r.bindingFields()...); err != nil {
		return true
	}
	doc, answered := docs[path]
	if !answered {
		return true
	}
	spans, err := parseDeletedTime(doc, r.Clock.Now())
	return err != nil || len(spans) > 0
}

// outsideDeletedTime returns nil when these chunks may go on.
func (r *DeletionReader) outsideDeletedTime(doc *pb.Document, chunks []DeletionBinding) error {
	verdict := r.judge(doc, chunks)
	r.judged(verdict)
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
	spans, err := parseDeletedTime(doc, r.Clock.Now())
	switch {
	case err != nil:
		return DeletedTimeUnreadable
	case len(spans) == 0:
		return ""
	case slices.ContainsFunc(chunks, func(b DeletionBinding) bool { return judgeDeletedTime(spans, b) == DeletedTimeHold }):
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

func parseDeletedTime(doc *pb.Document, now time.Time) ([]deletedInterval, error) {
	if doc == nil {
		return nil, nil
	}
	list := doc.Fields["spans"].GetArrayValue()
	if doc.Fields["version"].GetIntegerValue() != 1 || list == nil {
		return nil, ErrSpanUnknown
	}
	spans := make([]deletedInterval, 0, len(list.Values))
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
		spans = append(spans, deletedInterval{start, end})
	}
	return spans, nil
}

// judgeDeletedTime holds a piece that touches a deleted time. One without a sure date waits for as long as the time
// stands: nothing here can say that it is new.
func judgeDeletedTime(spans []deletedInterval, b DeletionBinding) DeletedTimeVerdict {
	if len(spans) == 0 {
		return DeletedTimeKeep
	}
	if b.Untrusted || b.Start <= 0 || b.End <= b.Start || math.IsInf(b.End, 0) {
		return DeletedTimeHold
	}
	start, end := captureInstant(b.Start), captureInstant(b.End)
	if slices.ContainsFunc(spans, func(s deletedInterval) bool { return s.start.Before(end) && start.Before(s.end) }) {
		return DeletedTimeHold
	}
	return DeletedTimeKeep
}
