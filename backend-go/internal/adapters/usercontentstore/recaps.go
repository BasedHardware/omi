package usercontentstore

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const recaps = "daily_summaries"

// Recaps lists or searches the owner’s recap snapshots.
func (s *Store) Recaps(ctx context.Context, c apix.Call, p usercontent.Page) ([]usercontent.Record, error) {
	var result []record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var readErr error
		result, readErr = scanRecaps(tx, p)
		return readErr
	})
	return result, err
}

func scanRecaps(tx docstore.TenantReadTx, p usercontent.Page) ([]record, error) {
	scan := docstore.GroupScan{Collection: recaps, FullDocument: true, Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true}
	budget := 1000
	remaining := 365
	page := newRecapPage(p)
	for budget > 0 {
		scan.Limit = min(50, budget)
		if !page.search {
			needed := min(scan.Limit, page.offset) + p.Limit - len(page.result)
			scan.Limit = min(scan.Limit, needed)
		}
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		// Keep the unfiltered tail for the scan cursor even on an empty visible page.
		visible, err := VisibleRecaps(tx, rows)
		if err != nil {
			return nil, err
		}
		if page.search {
			visible = visible[:min(len(visible), remaining)]
			remaining -= len(visible)
		}
		for _, row := range visible {
			page.add(row)
			if len(page.result) == p.Limit {
				return page.result, nil
			}
		}
		if len(rows) < scan.Limit || page.search && remaining == 0 {
			break
		}
		budget -= len(rows)
		tail := rows[len(rows)-1]
		scan.AfterPath, scan.After = tail.Path, []any{tail.Fields["date"]}
	}
	if p.Offset == 0 && page.valid == 0 && page.invalid > 0 || budget == 0 && !page.search {
		return nil, usercontent.ErrRecap
	}
	return page.result, nil
}

type recapPage struct {
	result                 []record
	offset, valid, invalid int
	search                 bool
	terms                  []string
	fold                   cases.Caser
}

func newRecapPage(p usercontent.Page) recapPage {
	fold := cases.Fold()
	return recapPage{result: []record{}, offset: p.Offset, search: p.Query != "", terms: strings.Fields(fold.String(p.Query)), fold: fold}
}

func (p *recapPage) add(raw record) {
	projected, ok := recapProjection(raw, false)
	if !ok {
		p.invalid++
		return
	}
	p.valid++
	if p.offset > 0 {
		p.offset--
		return
	}
	if !p.search || recapMatches(projected, p.terms, p.fold) {
		p.result = append(p.result, projected)
	}
}

// Recap reads one owner-scoped recap.
func (s *Store) Recap(ctx context.Context, c apix.Call, id string) (usercontent.Record, error) {
	var row record
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		return readableRecap(tx, id, &row)
	})
	if err != nil {
		return nil, err
	}
	result, ok := recapProjection(row, false)
	if !ok {
		return nil, usercontent.ErrRecap
	}
	return result, nil
}

func readableRecap(tx docstore.TenantReadTx, id string, row *record) error {
	found, e := tx.Get([]string{recaps, id}, row)
	if errors.Is(e, docstore.ErrPath) || e == nil && !found {
		return usercontent.ErrMissing
	}
	if e != nil {
		return e
	}
	visible, e := VisibleRecaps(tx, []docstore.ScanRow{{Fields: *row}})
	if e == nil && len(visible) == 0 {
		return usercontent.ErrMissing
	}
	return e
}

// Visibility commits the authoritative value before updating the share index.
func (s *Store) Visibility(ctx context.Context, c apix.Call, id, value string) error {
	owner := c.Tenant()
	ref, err := child(owner, recaps, id)
	if err != nil {
		return err
	}
	if s.cache == nil {
		return usercontent.ErrUnavailable
	}
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var row record
		if err := readableRecap(tx.TenantRead(ctx), id, &row); err != nil {
			return err
		}
		return tx.Update(ref, record{"visibility": value})
	})
	if errors.Is(err, docstore.ErrMissing) {
		return usercontent.ErrMissing
	}
	if err != nil {
		return err
	}
	if err = c.Err(); err != nil {
		return err
	}
	if value == "shared" {
		_, err = s.cache.Do(ctx, "SET", "daily-summary:"+id, owner)
	} else {
		_, err = s.cache.Del(ctx, "daily-summary:"+id)
	}
	if err != nil {
		return usercontent.ErrUnavailable
	}
	return nil
}

type publicOwner struct {
	owner    string
	canceled func() error
}

func (p publicOwner) Tenant() string { return p.owner }
func (p publicOwner) Err() error     { return p.canceled() }

// Shared rechecks visibility and the deletion markers against the share index candidate.
func (s *Store) Shared(ctx context.Context, c apix.Call, id string) (usercontent.Record, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	if c.Principal().Class != apix.AuthNone {
		return nil, usercontent.ErrMissing
	}
	if s.cache == nil {
		return nil, usercontent.ErrUnavailable
	}
	owner, found, err := s.cache.Get(ctx, "daily-summary:"+id)
	if err != nil {
		return nil, usercontent.ErrUnavailable
	}
	if !found {
		return nil, usercontent.ErrMissing
	}
	row, err := s.sharedRecap(ctx, publicOwner{owner: owner, canceled: ctx.Err}, id)
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, usercontent.ErrMissing) {
		return nil, usercontent.ErrMissing
	}
	if err != nil {
		return nil, usercontent.ErrUnavailable
	}
	result, ok := recapProjection(row, true)
	if !ok {
		return nil, usercontent.ErrMissing
	}
	return result, nil
}

func recapProjection(row record, public bool) (record, bool) {
	result, ok := recapFields(row, public)
	if !ok {
		return nil, false
	}
	for _, schema := range []struct {
		name, fields string
		private      bool
	}{
		{"highlights", "topic emoji summary conversation_ids", false},
		{"action_items", "description priority source_conversation_id completed", false},
		{"unresolved_questions", "question conversation_id", true},
		{"decisions_made", "decision conversation_id", false},
		{"knowledge_nuggets", "insight conversation_id", false},
		{"memories_learned", "memory_id content category captured_at", true},
		{"locations", "latitude longitude address conversation_id time", true},
		{"conversation_refs", "id title emoji started_at duration_seconds", true},
	} {
		raw, present := row[schema.name]
		if !public && schema.name == "memories_learned" && present && raw == nil {
			return nil, false
		}
		if public && schema.private {
			raw = nil
		}
		items, ok := projectList(raw, strings.Fields(schema.fields))
		if !ok {
			return nil, false
		}
		if items == nil && schema.name == "memories_learned" {
			items = []record{}
		}
		if items == nil {
			result[schema.name] = nil
		} else {
			result[schema.name] = items
		}
	}
	if _, err := json.Marshal(result); err != nil {
		return nil, false
	}
	return result, true
}

func recapFields(row record, public bool) (record, bool) {
	result := record{}
	if !public {
		maps.Copy(result, row)
	}
	for _, name := range []string{"id", "date", "headline", "overview", "day_emoji", "created_at", "window_start", "window_end"} {
		value := row[name]
		if public && (name == "created_at" || strings.HasPrefix(name, "window_")) {
			value = nil
		}
		if !validRecapValue(name, value) {
			return nil, false
		}
		result[name] = value
	}
	stats, ok := recapStats(row["stats"], public)
	result["stats"] = stats
	return result, ok
}

func recapStats(value any, public bool) (record, bool) {
	if value == nil {
		return nil, true
	}
	raw, ok := value.(record)
	if !ok {
		return nil, false
	}
	stats := record{"watching_minutes_unit": "minutes"}
	for key := range strings.FieldsSeq("total_conversations total_duration_minutes action_items_count memories_created action_items_created watching_minutes proactive_moments memories_learned_count summarized_conversations watching_minutes_basis watching_coverage reported_device_watching_minutes watching_by_hour") {
		value := raw[key]
		if key == "watching_by_hour" {
			if public || value == nil {
				stats[key] = nil
				continue
			}
			items, valid := projectList(value, []string{"hour", "minutes"})
			if !valid {
				return nil, false
			}
			stats[key] = items
			continue
		}
		if !recapFieldValid(key, value) {
			return nil, false
		}
		stats[key] = value
	}
	if unit, ok := raw["watching_minutes_unit"]; ok {
		if !recapFieldValid("watching_minutes_unit", unit) {
			return nil, false
		}
		stats["watching_minutes_unit"] = unit
	}
	return stats, true
}

func projectList(raw any, fields []string) ([]record, bool) {
	if raw == nil {
		return nil, true
	}
	values, ok := raw.([]any)
	if !ok {
		return nil, false
	}
	items := make([]record, 0, len(values))
	for _, value := range values {
		row, ok := value.(record)
		if !ok {
			return nil, false
		}
		item := record{}
		for _, field := range fields {
			value, present := row[field]
			if field == "category" && !present {
				value = ""
			}
			if !recapFieldValid(field, value) {
				return nil, false
			}
			item[field] = value
		}
		items = append(items, item)
	}
	return items, true
}

func recapFieldValid(key string, value any) bool {
	if value == nil {
		return key != "memory_id" && key != "content" && key != "category" && key != "watching_minutes_unit"
	}
	switch key {
	case "conversation_ids":
		list, ok := value.([]any)
		if !ok {
			return false
		}
		for _, id := range list {
			if _, ok := id.(string); !ok {
				return false
			}
		}
		return true
	case "completed":
		_, ok := value.(bool)
		return ok
	case "captured_at", "started_at", "hour":
		switch value.(type) {
		case time.Time, string:
			return true
		}
	case "latitude", "longitude":
		switch value.(type) {
		case float64, int64:
			return true
		}
	case "duration_seconds", "total_conversations", "total_duration_minutes", "action_items_count", "memories_created", "action_items_created", "watching_minutes", "proactive_moments", "memories_learned_count", "summarized_conversations", "reported_device_watching_minutes", "minutes":
		_, ok := value.(int64)
		return ok
	default:
		_, ok := value.(string)
		return ok
	}
	return false
}

func recapMatches(row record, terms []string, fold cases.Caser) bool {
	var readable []string
	add := func(value any) {
		if s, ok := value.(string); ok {
			readable = append(readable, s)
		}
	}
	add(row["headline"])
	add(row["overview"])
	for _, field := range []struct {
		name string
		keys []string
	}{
		{"highlights", []string{"topic", "summary"}}, {"action_items", []string{"description"}},
		{"unresolved_questions", []string{"question"}}, {"decisions_made", []string{"decision"}},
		{"knowledge_nuggets", []string{"insight"}}, {"memories_learned", []string{"content"}}, {"locations", []string{"address"}},
	} {
		items, ok := row[field.name].([]record)
		if !ok {
			continue
		}
		for _, item := range items {
			for _, key := range field.keys {
				add(item[key])
			}
		}
	}
	text := fold.String(strings.Join(readable, "\n"))
	for _, term := range terms {
		if !strings.Contains(text, term) {
			return false
		}
	}
	return len(terms) > 0
}

func validRecapValue(name string, value any) bool {
	if value == nil {
		return true
	}
	_, isText := value.(string)
	if name != "created_at" && !strings.HasPrefix(name, "window_") {
		return isText
	}
	_, ok := RecapTime(value)
	return ok
}

// RecapTime accepts both Firestore timestamps and the ISO strings written by
// the recap window producer. Legacy dates without an offset are UTC.
func RecapTime(value any) (time.Time, bool) {
	if stamp, ok := value.(time.Time); ok {
		return stamp, true
	}
	text, ok := value.(string)
	if !ok {
		return time.Time{}, false
	}
	stamp, _, ok := pyvalue.ParseStoredTime(text)
	return stamp, ok
}

// MCPRecap projects a read-masked recap. Memory fields require both the
// credential's scope and its current persisted grant, including on legacy rows.
func MCPRecap(raw map[string]any, memories bool) (map[string]any, bool) {
	row, ok := recapProjection(raw, false)
	if !ok {
		return nil, false
	}
	for k := range strings.FieldsSeq("hidden suppressed is_locked deleted pre_pairing_quarantined home_hidden_reason") {
		delete(row, k)
	}
	stats, valid := row["stats"].(record)
	if !valid || stats == nil {
		stats = record{}
		row["stats"] = stats
	}
	if !memories {
		for _, key := range []string{"memories_learned", "memories_learned_count", "memories_learned_coverage"} {
			delete(row, key)
		}
		delete(stats, "memories_learned_count")
		delete(stats, "memories_created")
	} else {
		learned, valid := row["memories_learned"].([]record)
		if !valid {
			return nil, false
		}
		row["memories_learned_count"] = len(learned)
		if row["memories_learned_coverage"] == nil {
			row["memories_learned_coverage"] = "not_recorded_by_legacy_producer; creations_not_reconstructed"
			if _, found := raw["memories_learned"]; found {
				row["memories_learned_coverage"] = "legacy_review_selection; coverage_unknown; not all stored memories"
			}
		}
		stats["memories_learned_count"] = len(learned)
		stats["stored_memories_created"] = stats["memories_created"]
		stats["fetchable_memories_created"] = nil
		stats["fetchable_memory_count_status"] = "not_measured; storage total is not a visible-memory count"
		stats["memory_count_basis"] = "storage_created_in_window; may include memories ineligible for review"
	}
	return row, true
}
