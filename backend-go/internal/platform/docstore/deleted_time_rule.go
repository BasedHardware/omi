package docstore

import (
	"crypto/sha256"
	"fmt"
	"slices"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// deletedAccount is what an owner deleted, what of it a person let through since, and which of these times were taken
// back. A pass opens a time that still stands. One taken back does not: another can cover the same sound. Items are single
// things without a time that a person let through, by the name of their row. Before settled no upload is proven.
type deletedAccount struct {
	spans, passes, lifted []deletedInterval
	items                 []string
	settled               time.Time
}

// proven says that the time of a chunk is worth something: its recorder did not doubt it, its sender marks the times that
// it guesses, and it came in after the upload door knew the deleted time.
func (a deletedAccount) proven(b DeletionBinding) bool {
	return !b.Untrusted && !b.Unproven && (b.Arrived.IsZero() || !b.Arrived.Before(a.settled))
}

// dated says that the bounds can be those of a recording.
func dated(b DeletionBinding) bool {
	return b.Start > 0 && b.Start < deletedTimeNone && b.End > b.Start && b.End-b.Start < deletedTimeNone
}

func heldReason(b DeletionBinding) string {
	if b.Unreadable {
		return "account_unreadable"
	}
	if b.Untrusted || b.Unproven || !dated(b) {
		return "no_sure_date"
	}
	return "deleted_time"
}

func parseDeletedTime(doc *pb.Document) (deletedAccount, error) {
	if doc == nil {
		return deletedAccount{}, nil
	}
	if version, ok := doc.Fields["version"].GetValueType().(*pb.Value_IntegerValue); !ok || version.IntegerValue != 1 {
		return deletedAccount{}, ErrSpanUnknown
	}
	var account deletedAccount
	for name, into := range map[string]*[]deletedInterval{"spans": &account.spans, "passes": &account.passes, "lifted": &account.lifted} {
		value := doc.Fields[name]
		if value == nil && name != "spans" {
			continue
		}
		var err error
		if *into, err = deletedTimeSpans(value); err != nil {
			return deletedAccount{}, err
		}
	}
	account.settled = deletedTimeSettles(doc.Fields["spans"])
	if value := doc.Fields["items"]; value != nil {
		list, ok := value.GetValueType().(*pb.Value_ArrayValue)
		if !ok {
			return deletedAccount{}, ErrSpanUnknown
		}
		for _, row := range list.ArrayValue.GetValues() {
			item, ok := row.GetMapValue().GetFields()["item"].GetValueType().(*pb.Value_StringValue)
			if !ok {
				return deletedAccount{}, ErrSpanUnknown
			}
			account.items = append(account.items, item.StringValue)
		}
	}
	return account, nil
}

// deletedTimeSettles is when an upload can be proven again: an hour after the latest time was set, and never if one of
// them does not say when that was.
func deletedTimeSettles(spans *pb.Value) (settled time.Time) {
	for _, row := range spans.GetArrayValue().GetValues() {
		set := row.GetMapValue().GetFields()["set_at"].GetTimestampValue()
		if !set.IsValid() {
			return time.Date(9999, 1, 1, 0, 0, 0, 0, time.UTC)
		}
		if at := set.AsTime().Add(deletedTimeSettled); at.After(settled) {
			settled = at
		}
	}
	return settled
}

// heldRow is the name of a chunk's row in the list for a person, as in Python (item_id in config/deleted_time.py).
func heldRow(b DeletionBinding) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte("piece:"+b.Key)))[:32]
}

func deletedTimeSpans(value *pb.Value) ([]deletedInterval, error) {
	list, ok := value.GetValueType().(*pb.Value_ArrayValue)
	if !ok {
		return nil, ErrSpanUnknown
	}
	var spans []deletedInterval
	for _, row := range list.ArrayValue.GetValues() {
		fields := row.GetMapValue().GetFields()
		// Only a stored null start means "everything before". A row that lost its start must not grow into it.
		start, end := fields["start"], fields["end"].GetTimestampValue()
		_, everything := start.GetValueType().(*pb.Value_NullValue)
		span := deletedInterval{}
		if end == nil || !end.IsValid() || (!everything && !start.GetTimestampValue().IsValid()) {
			return nil, ErrSpanUnknown
		}
		span.end = end.AsTime()
		if !everything {
			if span.start = start.GetTimestampValue().AsTime(); !span.start.Before(span.end) {
				return nil, ErrSpanUnknown
			}
		}
		spans = append(spans, span)
	}
	return spans, nil
}

// holds says whether a piece waits. One whose time is not proven waits for as long as the account has a deleted time:
// it is neither published nor erased.
func (a deletedAccount) holds(b DeletionBinding) bool {
	if len(a.spans) == 0 || slices.Contains(a.items, heldRow(b)) {
		return false
	}
	if !dated(b) {
		return true
	}
	start, end := captureInstant(b.Start), captureInstant(b.End)
	if slices.ContainsFunc(a.passes, func(s deletedInterval) bool { return !start.Before(s.start) && !end.After(s.end) }) {
		return false
	}
	if !a.proven(b) {
		return true
	}
	start, end = start.Add(-deletedTimeMargin), end.Add(deletedTimeMargin)
	return slices.ContainsFunc(a.spans, func(s deletedInterval) bool { return s.start.Before(end) && start.Before(s.end) })
}
