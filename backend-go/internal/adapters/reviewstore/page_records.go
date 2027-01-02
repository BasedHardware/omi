package reviewstore

import (
	"cmp"
	"maps"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (p *projection) pageRows(q docstore.GroupScan) ([]docstore.ScanRow, error) {
	if p.remaining < 1 || p.deadline.Sub(p.now()) <= 50*time.Millisecond {
		return nil, ErrEntityBudget
	}
	if q.Limit > p.remaining {
		return nil, ErrEntityBudget
	}
	q.DocumentIDDescending = true
	rows, err := p.tx.ScanChildren(nil, q)
	if len(rows) > p.remaining {
		return nil, ErrEntityBudget
	}
	p.remaining -= max(1, len(rows))
	return rows, err
}

func (p *projection) removed(ids []string) (docstore.DeletedSet, error) {
	slices.Sort(ids)
	ids = slices.Compact(ids)
	if len(ids) > p.remaining {
		return nil, ErrEntityBudget
	}
	p.remaining -= len(ids)
	removed, err := p.tx.DeletedConversations(ids)
	if err != nil {
		return nil, entityError(503, "Conversation temporarily unavailable")
	}
	return removed, nil
}

func (a *page) conversations(s *Store, p *projection) error {
	rows, err := p.pageRows(docstore.GroupScan{Collection: "conversations", Filters: []docstore.Filter{{Field: "discarded", Operator: "==", Value: false}}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, Limit: 100,
		Fields: []string{"id", "recording", "created_at", "started_at", "finished_at", "status", "discarded", "deleted", "pre_pairing_quarantined", "home_hidden_reason", "relevance_decision", "sync_relevance_user_kept", "has_photos", "user_title", "starred", "folder_user_set", "data_protection_level", "structured.title", "entity_ids", "workstream_id", "transcript_segments", "transcript_segments_compressed"}})
	if err != nil {
		return err
	}
	var ids []string
	aliases := map[string]string{}
	for _, row := range rows {
		id := path.Base(row.Path)
		stored := id
		if truthy(row.Fields["id"]) {
			stored = text(row.Fields["id"])
		}
		if !docstore.StorableID(stored) {
			a.withheld[id] = true
			continue
		}
		row.Fields["id"] = id
		prepared, e := p.prepareRow(s, a.uid, id, row.Fields)
		if e != nil {
			return e
		}
		if prepared != nil {
			ids = append(ids, id, stored)
			aliases[id], a.cache[id] = stored, prepared
		}
	}
	removed, err := p.removed(ids)
	if err != nil {
		return err
	}
	for id, alias := range aliases {
		if removed[id] || removed[alias] {
			delete(a.cache, id)
			a.withheld[id], a.withheld[alias] = true, true
		}
	}
	for id := range a.cache {
		delete(a.withheld, id)
	}
	return nil
}

func (a *page) hydrate(s *Store, p *projection, keys map[string]bool) error {
	var missing []string
	for _, id := range slices.Sorted(maps.Keys(keys)) {
		if _, cached := a.cache[id]; !cached && !a.withheld[id] && docstore.StorableID(id) {
			missing = append(missing, id)
		}
		if len(missing) == 100 {
			break
		}
	}
	if len(missing) > p.remaining {
		return ErrEntityBudget
	}
	p.remaining -= len(missing)
	// The by-ID lookup selects the card fields used by presentation and history.
	docs, err := p.tx.GetMasked("conversations", missing, []string{
		"recording", "status", "discarded", "deleted", "dream_duplicate_of", "sync_bridge_pending",
		"pre_pairing_quarantined", "home_hidden_reason", "relevance_decision", "sync_relevance_user_kept",
		"has_photos", "starred", "folder_user_set", "created_at", "started_at", "finished_at",
		"record_lane_owner", "record_projection_revision", "record_upload_failed", "is_locked", "user_title",
		"structured.title", "structured.overview", "go_recording_state",
		"has_content", "sync_merged_into", "sync_content_revision", "finalization_status", "record_admitted_at",
		"record_audio_partial", "record_upload_sessions", "home_transcription_queue_observed_at",
		"home_transcription_pending_at", "home_transcription_deadline_at",
		"episode_transcription_pending_at", "episode_transcription_deadline_at",
		"server_batch_audio_received", "server_batch_audio_closed", "server_batch_audio_start", "server_batch_audio_end",
		"summary_due_at", "summary_output_present", "summary_completed_at",
	})
	if err != nil {
		return err
	}
	var visible []string
	for i, row := range docs {
		if !row.Exists {
			continue
		}
		id := missing[i]
		row.Fields["id"] = id
		// get_mcp_conversations_by_id checks presentation before deletion markers.
		ok, e := s.CardVisible(row.Fields, true)
		if e != nil {
			return review.MalformedProjection()
		}
		if ok {
			visible = append(visible, id)
			a.cache[id] = row.Fields
		}
	}
	return a.filterCards(s, p, visible)
}

func (a *page) filterCards(s *Store, p *projection, visible []string) error {
	removed, err := p.removed(visible)
	if err != nil {
		return err
	}
	for _, id := range visible {
		if removed[id] {
			delete(a.cache, id)
			continue
		}
		// Entity facts and recent conversations recheck product visibility.
		// A held card stays resolved so the other section need not fetch it again.
		ok, e := s.CardVisible(a.cache[id], false)
		if e != nil {
			return review.MalformedProjection()
		}
		if !ok {
			a.cache[id] = nil
		}
	}
	return nil
}

func (a *page) tasks(p *projection) error {
	state, err := p.get("task_intelligence_control", "state")
	if err != nil {
		return err
	}
	generation := accountGeneration(state)
	rows, err := p.pageRows(docstore.GroupScan{Collection: "action_items", Filters: []docstore.Filter{{Field: "workstream_id", Operator: "==", Value: a.target.ID}}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, Limit: 100, FullDocument: true})
	if err != nil {
		return err
	}
	var ids []string
	var candidates []docstore.ScanRow
	for _, row := range rows {
		fields := row.Fields
		status, set := fields["status"]
		if fields["pre_pairing_quarantined"] == true || fields["home_hidden_reason"] == "pre_account_untrusted_capture" || (set && status != "active") || (!set && truthy(fields["completed"])) || !matchesGeneration(fields, generation) {
			continue
		}
		if source := fields["conversation_id"]; truthy(source) {
			id := text(source)
			if !docstore.StorableID(id) || a.withheld[id] {
				continue
			}
			ids = append(ids, id)
		}
		candidates = append(candidates, row)
	}
	removed, err := p.removed(ids)
	if err != nil {
		return err
	}
	return a.taskRefs(candidates, removed)
}

func (a *page) taskRefs(candidates []docstore.ScanRow, removed docstore.DeletedSet) error {
	tasks := []map[string]any{}
	for _, row := range candidates {
		fields := row.Fields
		if id := text(fields["conversation_id"]); id != "" {
			if removed[id] {
				continue
			}
			a.recent[id] = true
		}
		owner, set := fields["owner"]
		if !set {
			owner = "unknown"
		}
		if truthy(fields["owner_label"]) {
			owner = fields["owner_label"]
		}
		if _, ok := fields["description"].(string); !ok || !optionalText(owner) || !optionalText(fields["waiting_on"]) {
			return review.MalformedProjection()
		}
		var due any
		if dt, ok := wireDateUTC(fields["due_at"]); ok {
			due = dt
		}
		tasks = append(tasks, map[string]any{"task_id": path.Base(row.Path), "description": fields["description"], "owner_label": owner, "due_at": due, "waiting_on": fields["waiting_on"]})
	}
	a.body["open_tasks"] = tasks[:min(30, len(tasks))]
	return nil
}

func conversationTitle(row map[string]any) string {
	return cmp.Or(text(row["user_title"]), text(asObject(row["structured"])["title"]))
}

func (a *page) recentConversations(s *Store, p *projection) error {
	for id := range a.withheld {
		delete(a.recent, id)
	}
	if err := a.hydrate(s, p, a.recent); err != nil {
		return err
	}
	type ref struct {
		ID       string    `json:"conversation_id"`
		Title    string    `json:"title"`
		Started  time.Time `json:"started_at"`
		Duration int       `json:"duration_seconds"`
	}
	recent := []ref{}
	for i, id := range slices.Sorted(maps.Keys(a.recent)) {
		if i == 100 {
			break
		}
		row := a.cache[id]
		if a.hides != nil && a.hides(row) {
			continue
		}
		start, ok := row["started_at"].(time.Time)
		if !ok {
			start, ok = row["created_at"].(time.Time)
		}
		if !ok {
			continue
		}
		end, finished := row["finished_at"].(time.Time)
		if !finished {
			end = start
		}
		recent = append(recent, ref{id, conversationTitle(row), start, max(0, int(end.Sub(start).Seconds()))})
	}
	slices.SortStableFunc(recent, func(x, y ref) int { return y.Started.Compare(x.Started) })
	a.body["recent_conversations"] = recent[:min(10, len(recent))]
	return nil
}
