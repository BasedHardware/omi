package goalstore

import (
	"fmt"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (m mutation) appendEvent(g goals.Document) (goals.Document, error) {
	proposal := maps.Clone(m.w.Fields)
	eventID := m.eventID
	if m.w.Operation == goals.Progress {
		metric := storedMetric(g)
		if metric == nil {
			metric = goals.Document{"type": "numeric", "target": 0.0, "min": nil, "max": nil, "unit": nil}
		}
		metric["current"] = proposal["current_value"]
		proposal = goals.Document{"kind": "metric_update", "summary": "Metric updated", "metric": metric, "evidence_refs": []any{}}
	} else {
		eventID = "gpe_" + digest(fmt.Sprintf("%s:%d:%s:%s", m.owner, m.w.Generation, m.w.ID, m.w.Key))[:32]
	}
	ref, err := docstore.Doc("users", m.owner, "goals", m.w.ID, "events", eventID)
	if err != nil {
		return nil, err
	}
	var existing goals.Document
	found, err := m.tx.Get(ref, &existing)
	if err != nil {
		return nil, err
	}
	if found {
		keys := []string{"kind", "summary", "metric", "evidence_refs"}
		if requestHash(eventWire(fields(existing, keys...))) != requestHash(eventWire(fields(proposal, keys...))) {
			return nil, conflict("progress event idempotency key was reused with different content")
		}
		return existing, nil
	}
	metric, hasMetric := proposal["metric"].(goals.Document)
	var date string
	if hasMetric {
		local, timeErr := localTime(m.tx.Get, m.parent, m.now)
		if timeErr != nil {
			return nil, timeErr
		}
		date = local.Format(time.DateOnly)
	}
	sequence := integer(g["latest_progress_sequence"]) + 1
	record := maps.Clone(proposal)
	record["event_id"], record["goal_id"], record["sequence"], record["created_at"] = eventID, m.w.ID, sequence, m.now
	removeNulls(record)
	if createErr := m.tx.Create(ref, record); createErr != nil {
		return nil, createErr
	}
	patch := goals.Document{"latest_progress_sequence": sequence}
	if hasMetric {
		patch["metric"] = metric
		aliases(patch, metric)
		history, pathErr := docstore.Doc("users", m.owner, "goals", m.w.ID, "goal_history", date)
		if pathErr != nil {
			return nil, pathErr
		}
		if writeErr := m.tx.Set(history, goals.Document{"date": date, "value": metric["current"], "recorded_at": m.now}); writeErr != nil {
			return nil, writeErr
		}
	}
	updated, err := m.update(g, patch)
	if m.w.Operation == goals.Progress {
		return updated, err
	}
	return record, err
}

func removeNulls(data goals.Document) {
	for key, value := range data {
		switch v := value.(type) {
		case nil:
			delete(data, key)
		case goals.Document:
			cloned := maps.Clone(v)
			removeNulls(cloned)
			data[key] = cloned
		case []any:
			list := make([]any, len(v))
			for i, child := range v {
				list[i] = child
				if item, ok := child.(goals.Document); ok {
					cloned := maps.Clone(item)
					removeNulls(cloned)
					list[i] = cloned
				}
			}
			data[key] = list
		}
	}
}
