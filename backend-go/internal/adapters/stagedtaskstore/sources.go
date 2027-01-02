package stagedtaskstore

import (
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// sourceStates checks conversations. A quarantined or withdrawn one hides what was made from it.
func sourceStates(tx docstore.TenantReadTx, conversations []string) (docstore.SourceStates, error) {
	return tx.SourceStates(conversations, docstore.SourceRule{
		Fields: append(playback.PairingReadFields(), playback.WithdrawalReadFields()...),
		Hidden: func(row map[string]any) bool { return playback.Quarantined(row) || playback.Withdrawn(row) },
	})
}

// legacySources maps each stored historical row to its conversation, or to "" when it names none.
type legacySources map[string]string

func stringField(row map[string]any, name string) string {
	if value, ok := row[name].(string); ok {
		return value
	}
	return ""
}

// conversations lists where a Candidate comes from: the conversations it cites, and those of the
// historical rows it stands for.
func (l legacySources) conversations(row stagedtasks.Document) []string {
	ids := docstore.TaskSources(row)
	for _, id := range stagedtasks.LegacyIDs(row) {
		ids = append(ids, l[id])
	}
	return ids
}

// onScreen reports whether the owner's screen showed the task too. That capture is a source of its own.
func onScreen(row stagedtasks.Document) bool {
	refs, ok := row["evidence_refs"].([]any)
	return ok && slices.ContainsFunc(refs, func(ref any) bool { return object(ref)["kind"] == "local_screen" })
}

// gone reports whether the staged-task list hides a Candidate: the conversation it quotes, which
// is the first it cites, is withheld or locked, or all its sources were deleted (task_visible in
// backend/utils/action_item_visibility.py). A later source that is only withheld or locked is
// still left. So is a historical row whose conversation cannot be checked.
func (l legacySources) gone(row stagedtasks.Document, states docstore.SourceStates) bool {
	cited := docstore.TaskSources(row)
	if len(cited) > 0 && states.Restricted(cited[0]) {
		return true
	}
	if onScreen(row) {
		return false
	}
	for _, id := range stagedtasks.LegacyIDs(row) {
		conversation, stored := l[id]
		if stored && !docstore.StorableID(conversation) {
			return false
		}
		if stored {
			cited = append(cited, conversation)
		}
	}
	// A Candidate that cites nothing itself quotes the first historical row it stands for.
	return len(cited) > 0 && (states.Restricted(cited[0]) || !states.Shown(cited))
}

// goneRecord is gone for the routes that answer the stored Candidate with all its evidence, as
// GET /v1/candidates/{id} does in Python: one withheld or locked conversation hides it.
func (l legacySources) goneRecord(row stagedtasks.Document, states docstore.SourceStates) bool {
	return slices.ContainsFunc(docstore.TaskSources(row), states.Restricted) || l.gone(row, states)
}

// sourcesDeleted reads the historical rows that these Candidates stand for and the state of all
// their conversations. It returns which Candidates are gone.
func sourcesDeleted(tx docstore.TenantReadTx, rows ...stagedtasks.Document) (gone func(stagedtasks.Document) bool, err error) {
	var ids []string
	for _, row := range rows {
		ids = append(ids, stagedtasks.LegacyIDs(row)...)
	}
	slices.Sort(ids)
	ids = slices.DeleteFunc(slices.Compact(ids), func(id string) bool { return !docstore.StorableID(id) })
	if len(ids) > maxScanRows {
		return nil, scanLimit()
	}
	legacy := legacySources{}
	for chunk := range slices.Chunk(ids, 100) {
		found, readErr := tx.GetMany("staged_tasks", chunk)
		if readErr != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, readErr) // The row names the conversation to check.
		}
		for i, row := range found {
			if row.Exists {
				legacy[chunk[i]] = stringField(row.Fields, "conversation_id")
			}
		}
	}
	var conversations []string
	for _, row := range rows {
		conversations = append(conversations, legacy.conversations(row)...)
	}
	states, err := sourceStates(tx, conversations)
	return func(row stagedtasks.Document) bool { return legacy.goneRecord(row, states) }, err
}

// closeDeletedRows closes, in this read only, the open historical rows and the open Candidates
// that their sources hide. A row from a locked conversation stays as a locked preview.
func closeDeletedRows(tx docstore.TenantReadTx, rows, candidates []stagedtasks.Document) error {
	legacy := legacySources{}
	var open []stagedtasks.Document
	var conversations []string
	for _, row := range rows {
		legacy[stringField(row, "id")] = stringField(row, "conversation_id")
		if !pyvalue.Truthy(row["completed"]) {
			conversations = append(conversations, docstore.TaskSources(row)...)
		}
	}
	for _, row := range candidates {
		if row["status"] == "pending" && stagedtasks.Compatible(row) {
			open = append(open, row)
			conversations = append(conversations, legacy.conversations(row)...)
		}
	}
	states, err := sourceStates(tx, conversations)
	if err != nil {
		return err
	}
	for _, row := range rows {
		shown, visible := states.OwnerTask(row)
		if !visible {
			row["completed"] = true
		} else if pyvalue.Truthy(shown["is_locked"]) {
			row["description"] = docstore.LockedPreview(stringField(row, "description"))
		}
	}
	for _, row := range open {
		if legacy.gone(row, states) {
			row["status"] = "expired"
		}
	}
	return nil
}

// expireDeletedSources closes, in this read only, the open suggestions that their conversations
// hide. The rows stay in the sample, so a mute on one still covers its duplicates.
func expireDeletedSources(tx docstore.TenantReadTx, rows []stagedtasks.Document, now time.Time) error {
	var open []stagedtasks.Document
	for _, row := range rows {
		if stagedtasks.OpenSuggestion(row, now) {
			open = append(open, row)
		}
	}
	gone, err := sourcesDeleted(tx, open...)
	if err != nil {
		return err
	}
	for _, row := range open {
		if gone(row) {
			row["status"] = "expired"
		}
	}
	return nil
}

// Only the first visible row is promoted. Check its sources first, then work
// through bounded batches if hidden rows lead the ranking. Keep the same
// snapshot and legacy evidence rules as the list.
func firstVisible(tx docstore.TenantReadTx, rows, candidates []stagedtasks.Document) (string, error) {
	r := ranked{legacy: legacySources{}, rows: map[string]stagedtasks.Document{}, pending: map[string]stagedtasks.Document{}}
	for _, row := range rows {
		id := stringField(row, "id")
		r.legacy[id], r.rows[id] = stringField(row, "conversation_id"), row
	}
	for _, row := range candidates {
		if row["status"] == "pending" && stagedtasks.Compatible(row) {
			r.pending[stringField(row, "candidate_id")] = row
		}
	}
	order := stagedtasks.PromotionOrder(rows, candidates)
	for size := 1; len(order) > 0; size = 100 {
		batch := order[:min(size, len(order))]
		order = order[len(batch):]
		var ids []string
		for _, id := range batch {
			ids = append(ids, r.conversations(id)...)
		}
		states, err := sourceStates(tx, ids)
		if err != nil {
			return "", err
		}
		if i := slices.IndexFunc(batch, func(id string) bool { return r.visible(id, states) }); i >= 0 {
			return batch[i], nil
		}
	}
	return "", nil
}

// ranked holds the rows of the staged-task list by public ID. A Candidate takes precedence.
type ranked struct {
	legacy        legacySources
	rows, pending map[string]stagedtasks.Document
}

func (r ranked) conversations(id string) []string {
	if row := r.pending[id]; row != nil {
		return r.legacy.conversations(row)
	}
	return docstore.TaskSources(r.rows[id])
}

func (r ranked) visible(id string, states docstore.SourceStates) bool {
	if row := r.pending[id]; row != nil {
		return !r.legacy.gone(row, states)
	}
	_, visible := states.OwnerTask(r.rows[id])
	return visible
}
