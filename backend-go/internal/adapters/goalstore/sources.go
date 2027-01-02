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
		Fields: append(playback.PairingReadFields(), playback.WithdrawalReadFields()...),
		Hidden: func(row map[string]any) bool { return playback.Quarantined(row) || playback.Withdrawn(row) },
	}
}

// visibleTasks drops the tasks whose source conversation is gone or withheld, as
// _task_responses_from_snapshots does (backend/database/workstreams.py). A task from a locked
// conversation stays as a locked preview. Python answers a source it cannot check with a partial
// list; here the whole read fails.
func visibleTasks(tx docstore.TenantReadTx, rows []docstore.ScanRow) ([]docstore.ScanRow, error) {
	var ids []string
	for _, row := range rows {
		ids = append(ids, docstore.TaskSources(row.Fields)...)
	}
	sources, err := tx.SourceStates(ids, sourceRule())
	if err != nil {
		return nil, err
	}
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
	return shown, nil
}

// visibleEvents drops the events that cite a withheld or locked conversation, and those whose
// conversations are all deleted. The page is not refilled.
func visibleEvents(tx docstore.TenantReadTx, events []goals.Document) ([]goals.Document, error) {
	var ids []string
	for _, event := range events {
		ids = append(ids, docstore.TaskSources(event)...)
	}
	sources, err := tx.SourceStates(ids, sourceRule())
	if err != nil {
		return nil, err
	}
	return slices.DeleteFunc(events, func(event goals.Document) bool {
		cited := docstore.TaskSources(event)
		return !sources.Shown(cited) || slices.ContainsFunc(cited, sources.Restricted)
	}), nil
}
