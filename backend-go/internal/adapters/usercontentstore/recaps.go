package usercontentstore

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const recaps = "daily_summaries"

// Recaps lists or searches the owner’s recap snapshots.
func (s *Store) Recaps(ctx context.Context, c apix.Call, p usercontent.Page) ([]usercontent.Record, error) {
	readCtx := ctx
	if p.Query == "" {
		var cancel context.CancelFunc
		readCtx, cancel = context.WithTimeout(ctx, s.RecapReadBudget)
		defer cancel()
	}
	var result []record
	err := s.docs.ReadTenant(readCtx, c, func(tx docstore.TenantReadTx) error {
		var readErr error
		result, readErr = scanRecaps(tx, p, s.RecapMaxDocuments)
		return readErr
	})
	if err != nil {
		if errors.Is(readCtx.Err(), context.DeadlineExceeded) {
			return nil, usercontent.ErrRecap
		}
		return nil, err
	}
	s.refreshLearning(ctx, c, result)
	return result, nil
}

func scanRecaps(tx docstore.TenantReadTx, p usercontent.Page, documents int) ([]record, error) {
	page := newRecapPage(p)
	if !page.search {
		page.budget = &documents
	}
	scan := docstore.Stream{
		Collection: recaps, Orders: []docstore.ScanOrder{{Field: "date", Descending: true}},
		Fields: strings.Fields(`id date headline overview day_emoji created_at window_start window_end stats
			visibility hidden pre_pairing_quarantined home_hidden_reason status generated_at regenerated_at
			window_basis covers_until coverage_basis read_contract_version action_items_coverage
			memories_learned_count memories_learned_coverage highlights action_items unresolved_questions
			decisions_made knowledge_nuggets memories_learned locations conversation_refs`),
	}
	err := tx.StreamChildren(scan, func(row docstore.ScanRow) (bool, error) {
		if page.budget != nil {
			documents--
			if documents < 0 {
				return false, usercontent.ErrRecap
			}
		}
		if !page.candidate(row.Fields) {
			return false, nil
		}
		page.pending = append(page.pending, row.Fields)
		if len(page.pending) < 25 && len(page.pending)-page.offset < page.remaining {
			return false, nil
		}
		return page.flush(tx, p.Limit)
	})
	if err != nil {
		return nil, err
	}
	if _, err = page.flush(tx, p.Limit); err != nil {
		return nil, err
	}
	if p.Offset == 0 && page.valid == 0 && page.invalid > 0 {
		return nil, usercontent.ErrRecap
	}
	return page.result, nil
}

type recapPage struct {
	result, pending        []record
	offset, valid, invalid int
	remaining              int
	budget                 *int
	search                 bool
	terms                  []string
	fold                   cases.Caser
}

func newRecapPage(p usercontent.Page) recapPage {
	fold := cases.Fold()
	page := recapPage{result: []record{}, offset: p.Offset, remaining: p.Limit, search: p.Query != "", terms: strings.Fields(fold.String(p.Query)), fold: fold}
	if page.search {
		page.remaining = 365
	}
	return page
}

// The list validates before source lookups and offset. Search validates
// only after counting its 365 newest visible records.
func (page *recapPage) candidate(row record) bool {
	if hiddenRecap(row) {
		return false
	}
	if !page.search {
		if _, ok := ownerRecap.project(row); !ok {
			page.invalid++
			return false
		}
	}
	return true
}

// Match get_daily_summaries: group eligible rows across skipped documents,
// then check their distinct source IDs once before applying the offset.
func (page *recapPage) flush(tx docstore.TenantReadTx, limit int) (bool, error) {
	visible, err := visibleRecaps(tx, page.pending, page.budget)
	if err != nil {
		return false, err
	}
	page.pending = page.pending[:0]
	for _, row := range visible {
		if len(page.result) < limit {
			page.add(row)
		}
	}
	if page.search {
		page.remaining -= len(visible)
	} else {
		page.remaining = limit - len(page.result)
	}
	return page.remaining == 0, nil
}

func (page *recapPage) add(raw record) {
	projected, ok := ownerRecap.project(raw)
	if !ok {
		page.invalid++
		return
	}
	page.valid++
	if page.offset > 0 {
		page.offset--
		return
	}
	if !page.search || recapMatches(projected, page.terms, page.fold) {
		page.result = append(page.result, projected)
	}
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
		if readErr := editableRecap(tx, owner, ref); readErr != nil {
			return readErr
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
		err = (RedisRecapShareIndex{Cache: s.cache}).RemoveIfOwner(ctx, owner, id)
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
	result, ok := publicRecap.project(row)
	if !ok {
		return nil, usercontent.ErrMissing
	}
	return result, nil
}

type recapView uint8

const (
	ownerRecap recapView = iota
	publicRecap
	mcpRecap
)

func (v recapView) project(row record) (record, bool) {
	result, ok := v.fields(row)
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
		if v != publicRecap && schema.name == "memories_learned" && present && raw == nil {
			return nil, false
		}
		if v == publicRecap && schema.private {
			raw = nil
		}
		items, ok := v.projectList(raw, strings.Fields(schema.fields))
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

func (v recapView) fields(row record) (record, bool) {
	result := record{}
	if v != publicRecap {
		if _, valid := v.value("visibility", row["visibility"]); !valid {
			return nil, false
		}
		result["visibility"] = row["visibility"]
		for k := range strings.FieldsSeq("status generated_at regenerated_at window_basis covers_until coverage_basis read_contract_version action_items_coverage memories_learned_count memories_learned_coverage") {
			if value, ok := row[k]; ok {
				// Extra fields are untyped in Python. Only actual timestamps are serialized.
				if stamp, isTime := value.(time.Time); isTime && v == ownerRecap {
					value = pyvalue.DateTime(stamp)
				}
				result[k] = value
			}
		}
	}
	for _, name := range []string{"id", "date", "headline", "overview", "day_emoji", "created_at", "window_start", "window_end"} {
		value := row[name]
		if v == publicRecap && (name == "created_at" || strings.HasPrefix(name, "window_")) {
			value = nil
		}
		value, valid := v.value(name, value)
		if !valid {
			return nil, false
		}
		result[name] = value
	}
	stats, ok := v.stats(row["stats"])
	result["stats"] = stats
	return result, ok
}

func (v recapView) stats(value any) (record, bool) {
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
			if v == publicRecap || value == nil {
				stats[key] = nil
				continue
			}
			items, valid := v.projectList(value, []string{"hour", "minutes"})
			if !valid {
				return nil, false
			}
			stats[key] = items
			continue
		}
		value, valid := v.value(key, value)
		if !valid {
			return nil, false
		}
		stats[key] = value
	}
	if unit, ok := raw["watching_minutes_unit"]; ok {
		if _, valid := v.value("watching_minutes_unit", unit); !valid {
			return nil, false
		}
		stats["watching_minutes_unit"] = unit
	}
	return stats, true
}

func (v recapView) projectList(raw any, fields []string) ([]record, bool) {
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
			value, valid := v.value(field, value)
			if !valid {
				return nil, false
			}
			if v == ownerRecap && (field == "latitude" || field == "longitude") {
				value = coordinate(value)
			}
			item[field] = value
		}
		items = append(items, item)
	}
	return items, true
}

func (v recapView) value(key string, value any) (any, bool) {
	if value == nil {
		return nil, key != "memory_id" && key != "content" && key != "category" && key != "watching_minutes_unit"
	}
	switch key {
	case "conversation_ids":
		list, ok := value.([]any)
		if !ok {
			return nil, false
		}
		for _, id := range list {
			if _, ok := id.(string); !ok {
				return nil, false
			}
		}
		return value, true
	case "completed":
		_, ok := value.(bool)
		return value, ok
	case "created_at", "window_start", "window_end", "captured_at", "started_at", "hour":
		// MCP resolves offsets after computing generated_at and covers_until.
		// Keep strings and timestamps intact until then, including legacy rows.
		if v == ownerRecap {
			stamp := pyvalue.DateTime(value)
			return stamp, stamp != ""
		}
		switch value.(type) {
		case time.Time, string:
			return value, true
		}
	case "latitude", "longitude":
		switch value.(type) {
		case float64, int64:
			return value, true
		}
	case "duration_seconds", "total_conversations", "total_duration_minutes", "action_items_count", "memories_created", "action_items_created", "watching_minutes", "proactive_moments", "memories_learned_count", "summarized_conversations", "reported_device_watching_minutes", "minutes":
		return v.count(value)
	default:
		_, ok := value.(string)
		return value, ok
	}
	return nil, false
}

// Only the owner response model coerces text and booleans to counts.
func (v recapView) count(value any) (int64, bool) {
	switch value.(type) {
	case int64, float64:
		return pyvalue.Integer(value)
	}
	if v == ownerRecap {
		return pyvalue.Integer(value)
	}
	return 0, false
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
