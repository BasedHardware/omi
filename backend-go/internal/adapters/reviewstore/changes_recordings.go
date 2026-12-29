package reviewstore

import (
	"context"
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// RecordingReader checks every named card in the same snapshot as its journal.
type RecordingReader interface {
	ReviewFields() []string
	ReviewLines(context.Context, docstore.TenantReadTx, string, map[string]docstore.Snapshot, docstore.DeletedSet, map[string]bool) (map[string]review.Capture, error)
}

type recordingPage struct {
	cards  map[string]docstore.Snapshot
	marked docstore.DeletedSet
	live   map[string]bool
}

// A reconstruction can change both the source list and the card clock.
// Recheck even a seemingly intact capture after a recent deletion.
func (s *ChangesStore) projectRows(ctx context.Context, tx docstore.TenantReadTx, uid string, p recordingPage, rows []map[string]any, newest func() ([]docstore.ScanRow, error), hidden *[]string) ([]review.Change, error) {
	recent := make([]bool, len(rows))
	verify := map[string]bool{}
	for i, row := range rows {
		ids := changeConversations(row)
		change := asObject(row["change"])
		// Unnamed quotations can come from any recently removed source.
		quoted := change["context"] != nil || change["snippet"] != nil
		ownText := change["edit_kind"] == "vocabulary" || change["edit_kind"] == "memory" || change["edit_kind"] == "close_task"
		if !p.marked.Names(ids) && !quoted && !ownText {
			continue
		}
		since, err := deletedSince(row, newest)
		if err != nil {
			return nil, err
		}
		recent[i] = since
		for _, id := range ids {
			verify[id] = verify[id] || since
		}
	}
	captures, err := s.recordings.ReviewLines(ctx, tx, uid, p.cards, p.marked, verify)
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	visible := make([]review.Change, 0, len(rows))
	for i, row := range rows {
		cut, show := selectChange(row, captures, recent[i], p.live)
		if !show {
			*hidden = append(*hidden, hiddenCause(changeConversations(row), captures))
			continue
		}
		change, projectErr := projectChange(row, !cut)
		if projectErr != nil {
			return nil, projectErr
		}
		visible = append(visible, change)
	}
	return visible, nil
}

func selectChange(row map[string]any, cards map[string]review.Capture, recent bool, live map[string]bool) (bool, bool) {
	overlay := asObject(row["transcript_overlay"])
	change := asObject(row["change"])
	ids := changeConversations(row)
	if !recent && !slices.ContainsFunc(ids, func(id string) bool { return cards[id].Cut }) {
		return false, true
	}
	switch text(change["edit_kind"]) {
	case "title", "overview", "vocabulary":
		return true, false
	}
	if change["kind"] == "title_conversation" {
		return true, false
	}
	if overlay != nil {
		id := text(overlay["conversation_id"])
		if !validTargets(overlay, id, cards[id]) || slices.ContainsFunc(ids, func(other string) bool { return other != id && cards[other].Cut }) {
			return true, false
		}
	} else if !independentChange(row, live) {
		return true, false
	}
	change = maps.Clone(change)
	for _, key := range []string{"context", "reason", "snippet", "diff"} {
		delete(change, key)
	}
	row["change"] = change
	return true, true
}

func validTargets(overlay map[string]any, id string, card review.Capture) bool {
	var entries []map[string]any
	for _, raw := range list(overlay["corrections"]) {
		entry := asObject(raw)
		if owner := entry["conversation_id"]; owner != nil && owner != id {
			return false
		}
		entries = append(entries, entry)
	}
	return overlay["conversation_id"] == id && card.Keeps != nil && card.Keeps(entries)
}

func independentChange(row map[string]any, live map[string]bool) bool {
	change := asObject(row["change"])
	unanchored := change["edit_kind"] == "spelling" && len(changePeople(row)) == 0 && len(changeMemories(row)) == 0
	if change["kind"] == "label_speaker" || change["edit_kind"] == "transcript" || unanchored {
		return false
	}
	for _, v := range list(row["edits"]) {
		edit := asObject(v)
		if asObject(edit["before"])["transcript_segments"] != nil || asObject(edit["after"])["transcript_segments"] != nil {
			return false
		}
	}
	ids := []string{}
	for kind, keys := range map[string][]string{"task": changeTasks(row), "memory": changeMemories(row), "person": changePeople(row)} {
		for _, id := range keys {
			ids = append(ids, kind+"/"+id)
		}
	}
	return len(ids) > 0 && !slices.ContainsFunc(ids, func(id string) bool { return !live[id] })
}
