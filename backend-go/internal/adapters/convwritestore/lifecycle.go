package convwritestore

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func (s Store) remove(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	uid := c.Tenant()
	path, err := ref(uid, r.ID)
	if err != nil {
		return apix.Output{}, missing()
	}
	marker, err := docstore.Doc("users", uid, "deleted_conversations", r.ID)
	if err != nil {
		return apix.Output{}, err
	}
	var outcome string
	now := s.Clock.Now().UTC()
	var observed bool
	if err = s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var raw row
		var getErr error
		observed, getErr = tx.Get(path, &raw)
		return getErr
	}); err != nil {
		return apix.Output{}, err
	}
	commit := func(drop bool) error {
		return s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
			return s.arm(tx, uid, r, path, marker, observed, drop, now, &outcome)
		})
	}
	err = commit(false)
	if _, full := errors.AsType[*docstore.DocumentSizeError](err); full && outcome == "tombstoned" {
		// A row at the size limit has no room for the flag. The purge erases its content next anyway.
		err = commit(true)
	}
	if err != nil {
		return apix.Output{}, err
	}
	if outcome == "tombstoned" {
		if err = c.Err(); err != nil {
			return apix.Output{}, err
		}
		if err = s.Erase.Purge(ctx, c, convwrite.PurgePlan{ID: r.ID, RetractMemories: r.Flag, CancelTasks: r.Flag, DeleteTaskVectors: r.Flag, ScheduleAudio: r.Flag, DeleteFrames: true, DeleteEvidence: true, DeleteConversationVectors: true, DeleteChunkVectors: true}); err != nil {
			return apix.Output{}, convwrite.Refuse(503, "Conversation storage deletion is busy, please retry")
		}
	}
	return apix.Output{Status: 204, Header: map[string]string{"X-Omi-Delete-Outcome": outcome}}, nil
}

func (s Store) sources(ctx context.Context, c apix.Call, ids []string) ([]record, error) {
	uid := c.Tenant()
	rows := make([]record, len(ids))
	err := s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		for i, id := range ids {
			d, err := read(tx, uid, id)
			if err != nil {
				return err
			}
			if err = valid(d.data); err != nil {
				return err
			}
			rows[i] = d
		}
		return nil
	})
	return rows, err
}

func (s Store) merge(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if len(r.IDs) < 2 || len(r.IDs) > 100 {
		return apix.Output{}, convwrite.Refuse(400, "Merge requires 2 to 100 conversations")
	}
	seen := map[string]bool{}
	for _, id := range r.IDs {
		if seen[id] {
			return apix.Output{}, convwrite.Refuse(400, "Cannot merge duplicate conversations.")
		}
		seen[id] = true
	}
	rows, err := s.sources(ctx, c, r.IDs)
	if err != nil {
		return apix.Output{}, err
	}
	versions := make([]time.Time, len(rows))
	for i, d := range rows {
		versions[i] = d.version
		if str(d.data["transcript_corrections_moved_to"]) != "" {
			return apix.Output{}, convwrite.Refuse(400, "A conversation is already incorporated into a merged result.")
		}
		if status, ok := d.data["status"]; ok && status != "completed" {
			return apix.Output{}, convwrite.Refuse(400, fmt.Sprintf("Conversation %s is not ready (status: %v). Wait for it to complete.", r.IDs[i], status))
		}
	}
	if s.Jobs == nil || c.Err() != nil {
		return apix.Output{}, unavailable()
	}
	target, err := s.Jobs.Merge(ctx, c, r.IDs, versions, r.Flag)
	if err != nil {
		return apix.Output{}, err
	}
	if target == "" {
		return apix.Output{}, convwrite.Refuse(409, "Conversation changed during merge admission")
	}
	return apix.Output{Body: row{"status": "merging", "message": "Merge started", "conversation_ids": r.IDs, "merged_conversation_id": target, "warning": gapWarning(rows)}}, nil
}

func gapWarning(rows []record) any {
	slices.SortStableFunc(rows, func(a, b record) int { return stamp(a.data["started_at"]).Compare(stamp(b.data["started_at"])) })
	var warnings []string
	for i := 1; i < len(rows); i++ {
		end := stamp(rows[i-1].data["finished_at"])
		gap := stamp(rows[i].data["started_at"]).Sub(end)
		if !end.IsZero() && gap > time.Hour {
			warnings = append(warnings, fmt.Sprintf("%.1fh gap detected", gap.Hours()))
		}
	}
	if len(warnings) == 0 {
		return nil
	}
	return strings.Join(warnings, "; ")
}

func (s Store) external(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	rows, err := s.sources(ctx, c, []string{r.ID})
	if err != nil {
		return apix.Output{}, err
	}
	d := rows[0]
	m := d.data
	if s.Jobs == nil || c.Err() != nil {
		return apix.Output{}, unavailable()
	}
	switch r.Action {
	case "reprocess":
		engine, present := m["finalization_engine"]
		epoch, hasEpoch := m["finalization_owner_epoch"]
		if (!present && hasEpoch) || (present && (engine != "python" || number(epoch) <= 0)) {
			return apix.Output{}, convwrite.Refuse(409, "Conversation finalization is in progress")
		}
		if r.AppID != nil && *r.AppID != "" && m["processing_tier"] == "historical" {
			return apix.Output{}, convwrite.Refuse(400, "Historical conversations can only be reprocessed with Omi notes")
		}
		if r.Language == "" {
			r.Language = str(m["language"])
		}
		if r.Language == "" {
			r.Language = "en"
		}
		return s.Jobs.Reprocess(ctx, c, r, d.version)
	case "email":
		addresses := normalize(r.IDs)
		if len(addresses) == 0 {
			return apix.Output{}, convwrite.Refuse(400, "A valid recipient email is required")
		}
		sent, sendErr := s.Jobs.ShareEmail(ctx, c, r.ID, addresses, d.version)
		return apix.Output{Body: row{"sent_to": sent}}, sendErr
	}
	return s.calendar(ctx, c, r, m)
}

func normalize(ids []string) []string {
	var out []string
	for _, v := range ids {
		addr := strings.ToLower(strings.TrimSpace(v))
		local, domain, ok := strings.Cut(addr, "@")
		if !ok || local == "" || strings.Contains(domain, "@") || strings.IndexFunc(addr, unicode.IsSpace) >= 0 {
			continue
		}
		if len(domain) > 2 && strings.Contains(domain[1:len(domain)-1], ".") && !slices.Contains(out, addr) {
			out = append(out, addr)
		}
	}
	return out
}

func (s Store) arm(tx *docstore.Tx, uid string, r request, path, marker docstore.Ref, observed, drop bool, now time.Time, result *string) error {
	var m, tomb row
	exists, getErr := tx.Get(path, &m)
	if getErr != nil {
		return getErr
	}
	marked, getErr := tx.Get(marker, &tomb)
	if getErr != nil {
		return getErr
	}
	if marked && !exists {
		*result = "already_deleted"
		return nil
	}
	if observed != exists {
		return convwrite.Refuse(409, "Conversation changed during deletion; refresh and retry")
	}
	if s.Erase == nil {
		return unavailable()
	}
	parts, getErr := transcriptparts.Children(tx, path)
	if getErr != nil {
		return getErr
	}
	outcome, getErr := s.Erase.Arm(tx, uid, r.ID, r.Flag, m)
	if getErr != nil {
		return getErr
	}
	*result = outcome
	switch outcome {
	case "tombstoned", "held_deferred", "accepted_deferred":
	default:
		return unavailable()
	}
	fields := docstore.ConversationTombstone(r.ID, m, now)
	fields["client_session_id"] = obj(m["external_data"])["from_segments_client_session_id"]
	if marked {
		fields = row{}
	}
	if outcome == "held_deferred" {
		fields["legal_hold_deferred"] = true
		fields["erasure_armed"] = r.Flag || tomb["erasure_armed"] == true
	}
	if len(fields) > 0 {
		if err := tx.Merge(marker, fields); err != nil {
			return err
		}
	}
	if outcome == "tombstoned" {
		// Transcript parts go now. A deferred or held delete keeps them with its row.
		if err := transcriptparts.Erase(tx, parts); err != nil {
			return err
		}
	}
	if exists {
		// Every outcome hides the row with its marker, so a purge that stops leaves it hidden.
		return tx.Update(path, hidden(m, drop && outcome == "tombstoned"))
	}
	return nil
}

func hidden(m row, drop bool) row {
	patch := row{"deleted": true}
	if drop {
		patch["structured"] = docstore.DeleteField
		if _, manifest := m["transcript_segments"].(map[string]any); !manifest {
			patch["transcript_segments"] = docstore.DeleteField
		}
	}
	return patch
}

func (s Store) calendar(ctx context.Context, c apix.Call, r request, m row) (apix.Output, error) {
	start, end := m["started_at"], m["finished_at"]
	if start == nil {
		start = m["created_at"]
	}
	if end == nil {
		end = start
	}
	if r.Action == "auto" {
		if start == nil {
			return apix.Output{}, convwrite.Refuse(400, "Conversation has no timestamp information")
		}
		if stamp(start).IsZero() || stamp(end).IsZero() {
			return apix.Output{}, convwrite.Refuse(400, "Conversation has invalid timestamp information")
		}
	}
	event, err := s.Jobs.Calendar(ctx, c, r, stamp(start), stamp(end))
	if err != nil {
		return apix.Output{}, err
	}
	if event == nil {
		if r.Action == "auto" {
			return apix.Output{}, convwrite.Refuse(404, "No overlapping calendar event found")
		}
		return apix.Output{}, convwrite.Refuse(400, "Could not parse calendar event times")
	}
	r.Value = str(event["event_id"])
	return s.commit(ctx, c, r, event)
}
