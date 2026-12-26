package convwritestore

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"maps"
	"path"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	history     = "conversations"
	dirty       = "dirty"
	targetBytes = 2 << 20
)

type preparation struct {
	phase, cursor     string
	rebuild, checked  bool
	processed, bytes  int
	sources, receipts map[string]map[string]any
}

func (s *Store) work(state map[string]any) preparation {
	b := preparation{phase: cmp.Or(field(state["phase"]), history), cursor: field(state["cursor"]), rebuild: truthy(state["rebuild_all"]), sources: map[string]map[string]any{}, receipts: map[string]map[string]any{}}
	if truthy(state["policy_dirty"]) || state["schema"] == int64(1) && state["ready_members"] != s.ReadyMembers {
		b.phase, b.cursor, b.rebuild = history, "", true
	}
	if state["schema"] != int64(1) {
		b.phase, b.cursor = history, ""
	}
	if b.phase == "episodes" {
		b.phase, b.cursor = dirty, ""
	}
	b.checked = b.phase == dirty
	return b
}

// PrepareFeed advances one history or receipt page in the same transaction as its cards.
func (s *Store) PrepareFeed(ctx context.Context, c apix.Call) (map[string]any, error) {
	if s.HomeOff {
		return nil, convwrite.ErrHomeOff
	}
	uid := c.Tenant()
	refs, err := homeRefs(uid)
	if err != nil {
		return nil, err
	}
	var out map[string]any
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		state, _, e := refs.state(tx)
		if e != nil {
			return e
		}
		b := s.work(state)
		b.bytes = jsonBytes(state, true)
		if e = s.collect(tx, uid, refs.parent, &b); e != nil {
			return e
		}
		if e = b.write(tx, uid); e != nil {
			return e
		}
		ready := b.checked && b.processed == 0
		var cursor any
		if b.cursor != "" {
			cursor = b.cursor
		}
		out = map[string]any{"ready": ready, "processed": b.processed, "has_more": !ready}
		return tx.Merge(refs.control, map[string]any{"schema": 1, "phase": b.phase, "cursor": cursor, "ready": ready, "ready_members": s.ReadyMembers, "policy_dirty": false, "rebuild_all": b.rebuild && !ready})
	})
	return out, err
}

func (s *Store) collect(tx *docstore.Tx, uid string, parent docstore.Ref, b *preparation) error {
	q := docstore.GroupScan{Collection: history, Fields: strings.Fields(sourceFields), Limit: 50}
	if b.checked {
		q.Collection = links
		q.Fields = []string{"home_dirty"}
		q.Filters = []docstore.Filter{{Field: "home_dirty", Operator: "==", Value: true}}
	} else if b.cursor != "" {
		q.AfterPath = "users/" + uid + "/conversations/" + b.cursor
	}
	var page []docstore.ScanRow
	err := tx.ScanChildrenEach(parent, q, func(row docstore.ScanRow) (bool, error) {
		b.bytes += jsonBytes(row.Fields, true)
		page = append(page, row)
		return b.bytes >= targetBytes, nil
	})
	if err != nil {
		return err
	}
	if !b.checked && len(page) == 0 {
		b.phase, b.cursor = dirty, ""
	}
	for _, snap := range page {
		id := path.Base(snap.Path)
		if b.checked && b.bytes >= targetBytes {
			break
		}
		b.processed++
		if b.checked {
			b.receipts[id] = map[string]any{"home_dirty": false}
		} else {
			b.cursor = id
		}
		if err = s.prepareSource(tx, uid, id, snap, b); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) prepareSource(tx *docstore.Tx, uid, id string, snap docstore.ScanRow, b *preparation) error {
	row, err := b.load(tx, uid, id, &snap)
	if err != nil || row == nil {
		return err
	}
	if !b.rebuild && !b.checked && truthy(row["home_prepared"]) && row["home_prepared_source_version"] == row["home_source_version"] {
		return nil
	}
	row["id"] = id
	if b.bytes >= 3<<20 {
		b.receipts[id] = map[string]any{"home_dirty": true}
	} else {
		var marker docstore.Ref
		marker, err = docstore.Doc("users", uid, "deleted_conversations", id)
		if err != nil {
			return err
		}
		var doc map[string]any
		var removed bool
		removed, err = tx.Get(marker, &doc)
		if err != nil {
			return err
		}
		row["_home_deleted"] = removed
	}
	projection, err := s.project(uid, row, snap.UpdateTime)
	if err != nil {
		return err
	}
	b.sources[id] = projection
	return nil
}

func (b *preparation) write(tx *docstore.Tx, uid string) error {
	for _, id := range slices.Sorted(maps.Keys(b.sources)) {
		ref, err := docstore.Doc("users", uid, history, id)
		if err != nil {
			return err
		}
		if err = tx.Update(ref, b.sources[id]); err != nil {
			return err
		}
	}
	for _, id := range slices.Sorted(maps.Keys(b.receipts)) {
		ref, err := docstore.Doc("users", uid, links, id)
		if err != nil {
			return err
		}
		if err = tx.Merge(ref, b.receipts[id]); err != nil {
			return err
		}
	}
	return nil
}

func homeTime(row map[string]any, keys ...string) any {
	for _, key := range keys {
		if t, ok := row[key].(time.Time); ok {
			return t.UTC().Truncate(time.Microsecond)
		}
	}
	return nil
}

func (s *Store) project(uid string, row map[string]any, version time.Time) (map[string]any, error) {
	at := homeTime(row, "recorded_start", "started_at", "created_at")
	if at == nil {
		return nil, convwrite.ErrClock
	}
	structured, ok := asMap(row["structured"])
	if !ok && truthy(row["structured"]) {
		return nil, errors.New("invalid home source")
	}
	raw, err := json.Marshal(summary(row, structured))
	if err != nil {
		return nil, err
	}
	blob, err := s.Codec.Seal(uid, raw)
	if err != nil {
		return nil, err
	}
	step, visible, err := s.HomeStep(row)
	if err != nil {
		return nil, err
	}
	end := homeTime(row, "recorded_end", "finished_at")
	if row["status"] == "in_progress" {
		end = nil
	}
	sources := []string{}
	if truthy(row["source"]) {
		sources = append(sources, clip(row["source"], 64))
	}
	result := map[string]any{
		"home_display": blob, "home_display_version": revision(), "home_sort_at": at,
		"home_started_at": homeTime(row, "recorded_start", "started_at"), "home_finished_at": end,
		"home_projection_schema": 1, "home_has_tasks": truthy(structured["action_items"]),
		"home_prepared": true, "home_prepared_source_version": row["home_source_version"], "home_standalone": true,
		"home_member_count": 1, "home_sources": sources, "home_status": cmp.Or(field(row["status"]), "completed"),
		"home_step": step, "home_starred": truthy(row["starred"]), "home_is_locked": truthy(row["is_locked"]),
		"home_visible": visible && included(row, step),
	}
	if !truthy(row["home_source_version"]) {
		row["_updated"] = version
		result["home_legacy_source_updated_at"] = homeTime(row, "home_legacy_source_updated_at", "_updated")
	}
	return result, nil
}

func included(row map[string]any, step any) bool {
	for _, key := range []string{"recording", "home_hidden", "_home_deleted", "sync_merged_into", "discarded"} {
		if truthy(row[key]) {
			return false
		}
	}
	if !truthy(row["v3_derived"]) && (step == "failed" || step == "noise") {
		return false
	}
	if decision, ok := asMap(row["relevance_decision"]); ok && decision["verdict"] == "discard" {
		for _, key := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
			if truthy(row[key]) {
				return true
			}
		}
		return false
	}
	return true
}

func clip(raw any, n int) string {
	text, ok := raw.(string)
	if !ok {
		return ""
	}
	chars := []rune(text)
	return string(chars[:min(n, len(chars))])
}

func summary(row, structured map[string]any) display {
	if truthy(row["home_content_invalidated"]) {
		return display{Schema: 1}
	}
	pending := notesPending(structured)
	d := display{Schema: 1, Emoji: clip(structured["emoji"], 32), Pending: &pending}
	if truthy(row["is_locked"]) {
		return d
	}
	d.Title = cmp.Or(clip(row["user_title"], 240), clip(structured["title"], 240))
	d.Preview = cmp.Or(clip(structured["gist"], 320), clip(structured["overview"], 320))
	d.Available = d.Preview != ""
	return d
}

var placeholder = regexp.MustCompile(`(?i)^([-—–….*\s]+|(new|unknown) moment.*|untitled|none|null|in progress|processing[.…]*|transcribing[.…]*|writing notes[.…]*|conversation|talking|discussion notes|discussion [0-9]+)$`)

func notesPending(m map[string]any) bool {
	if title := strings.Join(strings.Fields(field(m["title"])), " "); title != "" && !placeholder.MatchString(title) {
		return false
	}
	if field(m["overview"]) != "" || field(m["gist"]) != "" || truthy(m["action_items"]) || truthy(m["events"]) {
		return false
	}
	sections, _ := asList(m["sections"])
	for _, raw := range sections {
		section, _ := asMap(raw)
		if field(section["body_markdown"]) != "" {
			return false
		}
	}
	return true
}

const sourceFields = `v3_derived recording home_hidden home_hidden_reason pre_pairing_quarantined id started_at created_at
recorded_start recorded_end finished_at status structured user_title starred is_locked discarded deleted
sync_merged_into dream_duplicate_of episode_id source has_content has_photos sync_relevance
relevance_decision sync_relevance_user_kept sync_processing_hold bridge_pending
record_projection_revision record_lane_owner sync_live_target record_audio_closed
server_batch_audio_closed record_phase finalization_status summary_retryable record_upload_failed
summary_delivery summary_backfill_blocked home_content_invalidated home_source_version home_prepared
home_prepared_source_version home_legacy_source_updated_at home_compat_owner sync_bridge_pending
folder_user_set episode_transcription_pending_at episode_transcription_deadline_at
server_batch_audio_start server_batch_audio_end summary_blocked_reason record_audio_partial
record_transcription_empty record_upload_sessions summary_due_at summary_completed_at
summary_output_present summary_title_provenance summary_first_pending_at first_week_summary
home_transcription_pending_at home_transcription_deadline_at record_admitted_at
home_transcription_queue_observed_at sync_content_revision server_batch_audio_received`

func (b *preparation) load(tx *docstore.Tx, uid, id string, snap *docstore.ScanRow) (map[string]any, error) {
	row := snap.Fields
	if b.checked || row["created_at"] == nil {
		ref, err := docstore.Doc("users", uid, history, id)
		if err != nil {
			return nil, err
		}
		var raw map[string]any
		created, version, err := tx.GetTimestamps(ref, &raw)
		if err != nil || version.IsZero() {
			return nil, err
		}
		snap.UpdateTime = version
		if b.checked {
			row = map[string]any{}
			for key := range strings.FieldsSeq(sourceFields) {
				if v, ok := raw[key]; ok {
					row[key] = v
				}
			}
			b.bytes += jsonBytes(row, true)
		}
		if row["created_at"] == nil {
			row["created_at"] = created
		}
	}
	return row, nil
}
