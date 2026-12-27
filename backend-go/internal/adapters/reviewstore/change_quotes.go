package reviewstore

import (
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// A change can quote speech without naming the conversation. This file decides whether the quote may
// still be shown.

// cleanupLead covers the time between a cleanup reading a conversation and writing its change.
const cleanupLead = 24 * time.Hour

// deletedSince reports whether a conversation was deleted since the change was made, or that this
// cannot be told. newest reads the latest deletion marker.
func deletedSince(row map[string]any, newest func() ([]docstore.ScanRow, error)) (bool, error) {
	markers, err := newest()
	if err != nil || len(markers) == 0 {
		return false, err
	}
	deleted, known := markers[0].Fields["deleted_at"].(time.Time)
	created, dated := row["created_at"].(time.Time)
	return !known || !dated || !deleted.Before(created.Add(-cleanupLead)), nil
}

// dropUnnamedSpeech leaves the quoted speech, its conversation's title and date, and the reason
// that explains it out of the answer when the change does not name that conversation and one was
// deleted since, because it can be the same one. The same unless exactly one conversation has the start
// and the title of the quoted one, and that one may be shown: imports deleted earlier left no marker.
func dropUnnamedSpeech(row map[string]any, checked docstore.DeletedSet, newest func() ([]docstore.ScanRow, error), begun func() (map[time.Time][]docstore.ScanRow, error)) error {
	change := asObject(row["change"])
	if change["context"] == nil || checked.Names(changeConversations(row)) {
		return nil
	}
	gone, err := deletedSince(row, newest)
	if err != nil {
		return err
	}
	if !gone {
		stored, err := begun()
		if err != nil {
			return err
		}
		start, dated := quotedStart(row)
		gone = !dated || !quotedThere(change, stored[start])
	}
	if !gone {
		return nil
	}
	delete(change, "context")
	delete(change, "reason")
	return nil
}

// quotedStart is the start of the conversation that a change quotes, as Python stored it with the quote.
func quotedStart(row map[string]any) (time.Time, bool) {
	switch date := asObject(asObject(row["change"])["context"])["conversation_date"].(type) {
	case time.Time:
		return date.UTC(), true
	case string:
		start, err := time.Parse(time.RFC3339Nano, date)
		return start.UTC(), err == nil
	}
	return time.Time{}, false
}

// quotedThere reports whether exactly one of the conversations with the quoted start has the quoted
// title, and that one may be shown. The correction itself can have changed that title.
func quotedThere(change map[string]any, begun []docstore.ScanRow) bool {
	quoted := text(asObject(change["context"])["conversation_title"])
	corrected := quoted
	if before := text(change["before"]); before != "" {
		corrected = strings.ReplaceAll(quoted, before, text(change["after"]))
	}
	fitting := slices.DeleteFunc(slices.Clone(begun), func(row docstore.ScanRow) bool {
		title := conversationTitle(row.Fields)
		return title != quoted && title != corrected
	})
	if len(fitting) != 1 {
		return false
	}
	row := fitting[0].Fields
	return row["deleted"] != true && row["is_locked"] != true && !playback.Quarantined(row)
}

// conversationTitle is the title that build_context in backend/models/review_context.py quotes.
func conversationTitle(row map[string]any) string {
	for _, value := range []any{row["user_title"], asObject(row["structured"])["title"], row["title"]} {
		if title := text(value); title != "" {
			return title
		}
	}
	return ""
}

// conversationsBegun returns the stored conversations that began when a quoted one did. Python quotes
// created_at as the start of a conversation without one. A page has no more rows than Firestore takes
// values in one "in" filter.
func conversationsBegun(tx docstore.TenantReadTx, rows []map[string]any) (map[time.Time][]docstore.ScanRow, error) {
	begun := map[time.Time][]docstore.ScanRow{}
	var starts []time.Time
	for _, row := range rows {
		if start, dated := quotedStart(row); dated && !slices.Contains(starts, start) {
			starts = append(starts, start)
		}
	}
	for _, field := range []string{"started_at", "created_at"} {
		starts = slices.DeleteFunc(starts, func(start time.Time) bool { return len(begun[start]) > 0 })
		if len(starts) == 0 {
			break
		}
		err := tx.StreamChildren(docstore.Stream{
			Collection: "conversations",
			Fields: append(playback.PairingReadFields(), "started_at", "created_at", "deleted", "is_locked",
				"user_title", "structured.title", "title"),
			Filters: []docstore.Filter{{Field: field, Operator: "in", Value: starts}},
		}, func(row docstore.ScanRow) (bool, error) {
			start, dated := row.Fields[field].(time.Time)
			if _, started := row.Fields["started_at"].(time.Time); dated && (field == "started_at" || !started) {
				begun[start.UTC()] = append(begun[start.UTC()], row)
			}
			return false, nil
		})
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
	}
	return begun, nil
}
