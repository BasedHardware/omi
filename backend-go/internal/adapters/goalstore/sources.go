package goalstore

import (
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// sourceRule names the conversations whose text no task or progress event may repeat.
func sourceRule() docstore.SourceRule {
	return docstore.SourceRule{
		Fields: append(playback.WithheldReadFields(), playback.WithdrawalReadFields()...),
		Hidden: func(row map[string]any) bool { return playback.Withheld(row) || playback.Withdrawn(row) },
	}
}

// sourceStates checks every conversation these tasks and events cite, each one once.
func sourceStates(tx docstore.TenantReadTx, tasks []docstore.ScanRow, events []goals.Document) (docstore.SourceStates, error) {
	var ids []string
	for _, row := range tasks {
		ids = append(ids, docstore.TaskSources(row.Fields)...)
	}
	for _, event := range events {
		ids = append(ids, docstore.TaskSources(event)...)
	}
	return tx.SourceStates(ids, sourceRule())
}

// visibleTasks drops the tasks whose source conversation is gone or withheld, as
// _task_responses_from_snapshots does (backend/database/workstreams.py). A task from a locked
// conversation stays as a locked preview. Python answers a source it cannot check with a partial
// list; here the whole read fails.
func visibleTasks(sources docstore.SourceStates, rows []docstore.ScanRow) []docstore.ScanRow {
	shown := rows[:0]
	for _, row := range rows {
		task, visible := sources.OwnerTask(row.Fields)
		if !visible {
			continue
		}
		if text, ok := task["description"].(string); ok && truth(task["is_locked"]) {
			task["description"] = docstore.LockedPreview(text)
		}
		row.Fields = task
		shown = append(shown, row)
	}
	return shown
}

// visibleEvents drops the events that cite a withheld or locked conversation, and those whose
// conversations are all deleted. The page is not refilled.
func visibleEvents(sources docstore.SourceStates, events []goals.Document) []goals.Document {
	return slices.DeleteFunc(events, func(event goals.Document) bool {
		cited := docstore.TaskSources(event)
		return !sources.Shown(cited) || slices.ContainsFunc(cited, sources.Restricted)
	})
}

// events reads the progress events that their conversations do not hide.
func events(tx docstore.TenantReadTx, ref []string, limit int) ([]goals.Document, error) {
	stored, err := storedEvents(tx, ref, limit)
	if err != nil {
		return nil, err
	}
	sources, err := sourceStates(tx, nil, stored)
	if err != nil {
		return nil, err
	}
	return visibleEvents(sources, stored), nil
}
