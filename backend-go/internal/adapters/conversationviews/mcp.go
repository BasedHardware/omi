package conversationviews

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type mcpDoc = map[string]any

// Deliberately omit transcript, apps, photos and calendar context from the
// list read. Only the public card fields below may cross the MCP boundary.
const mcpCardMask = "id created_at started_at finished_at arrival_at clock status language discarded deleted dream_duplicate_of sync_merged_into pre_pairing_quarantined recording kind home_hidden home_hidden_reason summary_covers_through structured.title structured.overview structured.category structured.emoji is_locked data_protection_level user_title source is_call call_platform calendar_event_id sync_bridge_pending relevance_decision sync_relevance_user_kept has_photos starred folder_user_set"

func mcpScan(uid string, q mcpoauth.ReadQuery) (docstore.GroupScan, mcpDoc, error) {
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields(mcpCardMask),
		Filters: []docstore.Filter{{Field: "discarded", Operator: "==", Value: false}, {Field: "status", Operator: "==", Value: "completed"}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true}
	categories := append([]string{}, q.Categories...)
	slices.Sort(categories)
	filters := mcpDoc{"categories": categories, "start": nil, "end": nil}
	if !q.Hidden {
		filters["shown_only"] = true
	}
	if q.Kind != "" {
		filters["kind"] = q.Kind
	}
	if len(categories) > 0 {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "structured.category", Operator: "in", Value: categories})
	}
	for _, bound := range []struct {
		key, op string
		value   *time.Time
	}{{"start", ">=", q.Start}, {"end", "<=", q.End}} {
		if bound.value != nil {
			filters[bound.key] = mcpStamp(*bound.value, time.UTC)
			scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: bound.op, Value: *bound.value})
		}
	}
	if q.Cursor != "" {
		pos, err := mcpoauth.Position(q.Cursor, uid, "get_conversations", filters)
		if err != nil {
			return scan, nil, err
		}
		id := mcpValue[string](pos["id"])
		ts := mcpValue[string](pos["ts"])
		stamp, e := time.Parse(time.RFC3339Nano, ts)
		if e != nil || !mcpoauth.ValidID(id) {
			return scan, nil, mcpoauth.ReadError(400, "Invalid cursor")
		}
		scan.After, scan.AfterPath = []any{stamp}, "users/"+uid+"/conversations/"+id
	}
	return scan, filters, nil
}

func mcpPosition(r docstore.ScanRow) mcpDoc {
	t := mcpValue[time.Time](r.Fields["created_at"])
	return mcpDoc{"ts": t.UTC().Format(time.RFC3339Nano), "id": r.Path[strings.LastIndexByte(r.Path, '/')+1:]}
}

// MCPList follows the hosted card scan's 500-document ceiling. Ask only
// for the missing visible slots plus one lookahead, never a count query.
func (s *Store) MCPList(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	uid := c.Tenant()
	scan, filters, err := mcpScan(uid, q)
	if err != nil {
		return nil, err
	}
	if q.Offset+q.Limit >= 250 {
		return nil, mcpoauth.ReadError(400, "Use a smaller limit and page with cursor instead of offset.")
	}
	var result mcpDoc
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, resume, e := mcpPage(tx, scan, q)
		if e != nil {
			return e
		}
		cards := make([]mcpDoc, 0, len(rows))
		for _, r := range rows {
			card, e := mcpCard(r, q.Zone)
			if e != nil {
				return e
			}
			selected, e := selectMCPFields(card, q.Fields)
			if e != nil {
				return e
			}
			cards = append(cards, selected)
		}
		result = mcpDoc{"conversations": cards, "has_more": resume != nil, "effective_limit": q.Limit, "timezone": q.Zone}
		if resume != nil {
			result["next_cursor"] = mcpoauth.ListCursor(uid, "get_conversations", filters, resume)
		}
		return nil
	})
	return result, err
}

func mcpPage(tx docstore.TenantReadTx, scan docstore.GroupScan, q mcpoauth.ReadQuery) ([]docstore.ScanRow, mcpDoc, error) {
	var rows []docstore.ScanRow
	skip := q.Offset
	// Reserve one tombstone lookup per scanned candidate within the 500-read ceiling.
	for left := 250; left > 0; {
		scan.Limit = min(left, skip+q.Limit+1-len(rows))
		window, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, nil, err
		}
		visible, err := visibleMCPCards(tx, window, q)
		if err != nil {
			return nil, nil, err
		}
		for _, r := range visible {
			if skip > 0 {
				skip--
				continue
			}
			if len(rows) == q.Limit {
				return rows, mcpPosition(rows[len(rows)-1]), nil
			}
			rows = append(rows, r)
		}
		if len(window) < scan.Limit {
			return rows, nil, nil
		}
		last := window[len(window)-1]
		left -= len(window)
		if left == 0 {
			return rows, mcpPosition(last), nil
		}
		scan, err = scan.AfterRow(last)
		if err != nil {
			return nil, nil, err
		}
	}
	return rows, nil, nil
}

// A live parent may survive an interrupted deletion. Read its tombstone
// in the same snapshot and before counting it toward the visible offset.
func visibleMCPCards(tx docstore.TenantReadTx, window []docstore.ScanRow, q mcpoauth.ReadQuery) ([]docstore.ScanRow, error) {
	var ids []string
	var candidates []docstore.ScanRow
	for _, r := range window {
		if listedMCP(r, q) {
			ids = append(ids, r.Path[strings.LastIndexByte(r.Path, '/')+1:])
			candidates = append(candidates, r)
		}
	}
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, err
	}
	out := candidates[:0]
	for i, marker := range markers {
		if !marker.Exists {
			out = append(out, candidates[i])
		}
	}
	return out, nil
}

func listedMCP(r docstore.ScanRow, q mcpoauth.ReadQuery) bool {
	f := r.Fields
	kind := mcpValue[string](f["kind"])
	if kind == "" {
		kind = "conversation"
	}
	if q.Kind != "" && kind != q.Kind || !q.Hidden && f["home_hidden"] == true {
		return false
	}
	row, err := storedProjection(f)
	return err == nil && mcpProtection(row.Protection) && !playback.Quarantined(f) && mcpVisibleRow(row, q.Now)
}

func mcpVisibleRow(row storedDetail, now time.Time) bool {
	return !row.Deleted && row.MergedInto == "" && row.Duplicate == "" && !row.Discarded &&
		valueOr(row.Status, "") != "failed" && (row.Recording == nil || !*row.Recording) && applyVisibility(&row, now, false) == nil
}

func mcpProtection(level string) bool {
	return level == "" || level == "standard" || level == "enhanced"
}

func mcpStamp(t time.Time, zone *time.Location) string {
	format := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		format += ".000000"
	}
	return t.In(zone).Format(format + "-07:00")
}

func mcpCard(r docstore.ScanRow, zone string) (mcpDoc, error) {
	f := r.Fields
	row, err := storedProjection(f)
	if err != nil {
		return nil, err
	}
	id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
	if row.ID != "" && row.ID != id || !mcpProtection(row.Protection) {
		return nil, ErrUnsupported
	}
	structured := mcpSummary(f, row)
	card := mcpDoc{"id": id, "structured": structured, "participants_included": false, "shown_on_home": f["home_hidden"] != true,
		"discarded": row.Discarded, "duration_seconds": nil, "arrival_at": nil, "is_call": nil}
	for _, k := range []string{"status", "language", "source", "call_platform", "calendar_event_id"} {
		v, ok := f[k].(string)
		if ok {
			card[k] = v
		} else {
			card[k] = nil
		}
	}
	if call, ok := f["is_call"].(bool); ok {
		card["is_call"] = call
	}
	if v, ok := f["clock"].(string); ok && v != "" && v != "legacy" {
		card["clock"] = v
		card["arrival_at"] = f["arrival_at"]
	}
	kind := mcpValue[string](f["kind"])
	if kind == "" {
		kind = "conversation"
	}
	if slices.Contains([]string{"conversation", "media", "background", "voice_work"}, kind) {
		card["kind"] = kind
	}
	if t, ok := f["summary_covers_through"].(time.Time); ok {
		card["summary_covers_through"] = t
	}
	for _, k := range []string{"created_at", "started_at", "finished_at"} {
		card[k] = f[k]
	}
	card["updated_at"] = r.UpdateTime
	card["revision"] = mcpRevision(card)
	loc, err := time.LoadLocation(zone)
	if err != nil {
		return nil, err
	}
	for _, key := range []string{"created_at", "started_at", "finished_at", "arrival_at", "updated_at"} {
		if stamp, ok := card[key].(time.Time); ok {
			card[key] = mcpStamp(stamp, loc)
		} else {
			card[key] = nil
		}
	}
	return card, nil
}

// Python's revision digest uses sorted keys and the default json separators.
func mcpRevision(card mcpDoc) string {
	material := mcpDoc{}
	for _, k := range []string{"created_at", "started_at", "finished_at", "status", "discarded", "language", "kind", "structured"} {
		material[k] = card[k]
		if v, ok := card[k].(time.Time); ok {
			material[k] = mcpStamp(v, time.UTC)
		}
	}
	raw, err := json.Marshal(material)
	if err != nil {
		return ""
	}
	var b strings.Builder
	quoted, escaped := false, false
	for _, r := range string(raw) {
		b.WriteRune(r)
		if !quoted && (r == ':' || r == ',') {
			b.WriteByte(' ')
		}
		if !escaped && r == '"' {
			quoted = !quoted
		}
		escaped = !escaped && r == '\\'
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(b.String())))[:16]
}

func selectMCPFields(card mcpDoc, fields []string) (mcpDoc, error) {
	if fields == nil {
		return card, nil
	}
	out := mcpDoc{"id": card["id"]}
	nested := mcpDoc{}
	for _, key := range fields {
		if val, ok := card[key]; ok {
			out[key] = val
			continue
		}
		name := strings.TrimPrefix(key, "structured.")
		if val, ok := mcpValue[mcpDoc](card["structured"])[name]; ok {
			nested[name] = val
			continue
		}
		if key != "summary_covers_through" && key != "kind" {
			return nil, mcpoauth.ReadError(400, "Unknown card field: "+key)
		}
	}
	if len(nested) > 0 && out["structured"] == nil {
		out["structured"] = nested
	}
	return out, nil
}

// MCPDetail seeks the exact parent and decodes only its transcript. It does
// not fetch photos, app results or attachments as the owner app route does.
func (s *Store) MCPDetail(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	uid := c.Tenant()
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	var result mcpDoc
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		row, card, e := s.readMCPDetail(tx, uid, q, budget)
		if e != nil {
			return e
		}
		result, e = s.mcpTranscript(uid, row, card, q)
		return e
	})
	if errors.Is(err, ErrMissing) {
		err = mcpoauth.ReadError(404, "Conversation not found. Use the full id from get_conversations; shortened id prefixes are not document ids.")
	}
	if errors.Is(err, ErrLocked) {
		err = mcpoauth.ReadError(402, "A paid plan is required to access this conversation.")
	}
	return result, err
}

func mcpValue[T any](v any) T {
	if typed, ok := v.(T); ok {
		return typed
	}
	var zero T
	return zero
}

func mcpSummary(f mcpDoc, row storedDetail) mcpDoc {
	structured := mcpDoc{"title": "", "overview": "", "category": "other", "emoji": ""}
	stored := mcpValue[mcpDoc](f["structured"])
	for k := range structured {
		if value, ok := stored[k].(string); ok {
			structured[k] = value
		}
	}
	if row.UserTitle != "" {
		structured["title"] = row.UserTitle
	}
	return structured
}

func (s *Store) readMCPDetail(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, budget *viewBudget) (storedDetail, mcpDoc, error) {
	target := "users/" + uid + "/conversations/" + q.ID
	projection := strings.Fields(mcpCardMask + " transcript_segments transcript_segments_compressed manual_speaker_assignments manual_speaker_assignments_compressed has_transcript_corrections")
	rows, e := tx.ScanChildren(nil, docstore.GroupScan{Collection: "conversations", Fields: projection, StartPath: target, Limit: 1})
	if e != nil {
		return storedDetail{}, nil, e
	}
	if len(rows) != 1 || rows[0].Path != target || playback.Quarantined(rows[0].Fields) {
		return storedDetail{}, nil, ErrMissing
	}
	row, e := storedProjection(rows[0].Fields)
	if e != nil {
		return storedDetail{}, nil, e
	}
	if row.ID != "" && row.ID != q.ID || !mcpVisibleRow(row, q.Now) {
		return storedDetail{}, nil, ErrMissing
	}
	deleted, err := hasTombstone(tx, q.ID)
	if err != nil {
		return storedDetail{}, nil, err
	}
	if deleted {
		return storedDetail{}, nil, ErrMissing
	}
	if row.Locked {
		return storedDetail{}, nil, ErrLocked
	}
	if rows[0].Fields["has_transcript_corrections"] == true || !mcpProtection(row.Protection) {
		return storedDetail{}, nil, mcpoauth.ReadError(503, "This transcript is unavailable.")
	}
	if e = s.hydrateDetailMultipart(tx, uid, q.ID, &row, false, budget); e != nil {
		return storedDetail{}, nil, e
	}
	card, e := mcpCard(rows[0], q.Zone)
	if e != nil {
		return storedDetail{}, nil, e
	}
	return row, card, nil
}
