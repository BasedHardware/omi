package main

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatreadstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type mcpRow = map[string]any

func (p *mcpReads) chatPage(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpRow, error) {
	const tool = "get_chat_messages"
	filters := mcpRow{}
	offset, err := mcpoauth.Offset(q, c.Tenant(), tool, filters)
	if err != nil {
		return nil, err
	}
	var rows []mcpRow
	err = chatreadstore.Bind(p.docs.ReadTenant)(ctx, c, func(s chatreadstore.Snapshot) error {
		var e error
		rows, e = s.MCPMessages(q.Limit+1, offset)
		return e
	})
	if err != nil {
		return nil, err
	}
	messages := []mcpRow{}
	for _, r := range rows {
		item := mcpRow{"id": mcpString(r, "id"), "text": mcpString(r, "text"), "sender": mcpString(r, "sender"), "type": nil, "created_at": nil}
		if v, ok := r["type"].(string); ok {
			item["type"] = v
		}
		if t, ok := r["created_at"].(time.Time); ok {
			item["created_at"] = t
		}
		if r["sender"] == "human" && r["server_input_source"] == "voice_upload" && (r["from_external_integration"] == nil || r["from_external_integration"] == false) {
			item["input_source"] = "voice_upload"
		}
		messages = append(messages, item)
	}
	return offsetEnvelope(c.Tenant(), tool, "messages", filters, messages, offset, q.Limit)
}

func offsetEnvelope(uid, tool, key string, filters mcpRow, rows []mcpRow, offset, limit int) (mcpRow, error) {
	n, err := admittedRows(rows, limit)
	if err != nil {
		return nil, err
	}
	out := mcpRow{key: rows[:n]}
	if n < len(rows) {
		out["next_cursor"] = mcpoauth.ListCursor(uid, tool, filters, mcpRow{"offset": offset + n})
	}
	return out, nil
}

func admittedRows(rows []mcpRow, limit int) (int, error) {
	n := 0
	for budget := 56000; n < len(rows) && n < limit; n++ {
		raw, err := json.Marshal(rows[n])
		if err != nil {
			return 0, err
		}
		budget -= len(raw) + strings.Count(string(raw), "\"") + strings.Count(string(raw), "\\") + 2
		if budget < 0 {
			break
		}
	}
	if n == 0 && len(rows) > 0 {
		return 0, mcpoauth.ReadError(400, "Item exceeds the response budget")
	}
	return n, nil
}

func mcpString(row mcpRow, k string) string {
	if s, ok := row[k].(string); ok {
		return s
	}
	return ""
}
func taskSource(r mcpRow) string {
	switch {
	case strings.TrimSpace(mcpString(r, "source")) != "":
		return mcpString(r, "source")
	case mcpString(r, "conversation_id") != "":
		return "conversation"
	case mcpString(r, "chat_session_id") != "" || mcpString(r, "message_id") != "":
		return "chat"
	case r["manually_added"] == true:
		return "manual"
	}
	return "unknown"
}

func taskItem(id string, r mcpRow, zone *time.Location) mcpRow {
	text := mcpString(r, "description")
	if r["is_locked"] != nil && r["is_locked"] != false && len([]rune(text)) > 70 {
		text = string([]rune(text)[:70]) + "..."
	}
	item := mcpRow{"id": id, "description": text, "completed": r["completed"] == true, "source": taskSource(r), "conversation_id": nil, "source_started_at": nil}
	if v := mcpString(r, "conversation_id"); mcpoauth.ValidID(v) {
		item["conversation_id"] = v
	}
	for _, k := range []string{"created_at", "due_at", "completed_at"} {
		item[k] = nil
		if stamp, ok := r[k].(time.Time); ok {
			item[k] = stamp.In(zone)
		}
	}
	return item
}

func displayStamp(t *time.Time) any {
	if t == nil {
		return nil
	}
	return t.UTC().Format("2006-01-02T15:04:05.999999-07:00")
}

func (p *mcpReads) taskPage(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpRow, error) {
	const tool = "get_action_items"
	zone, err := time.LoadLocation(q.Zone)
	if err != nil {
		return nil, err
	}
	if q.Since != nil {
		return p.taskSync(ctx, c, q, zone)
	}
	filters := mcpRow{"completed": q.Completed, "due_start": displayStamp(q.Start), "due_end": displayStamp(q.End)}
	offset, err := mcpoauth.Offset(q, c.Tenant(), tool, filters)
	if err != nil {
		return nil, err
	}
	result, err := p.itemStore().List(ctx, c, actionitemstore.ListQuery{Limit: q.Limit + 1, Offset: offset, Completed: q.Completed, DueStart: q.Start, DueEnd: q.End, Budget: actionitemstore.Budget{MaxDocuments: 5000, Deadline: q.Now.Add(5 * time.Second)}})
	if err != nil {
		return nil, err
	}
	if result.Truncated {
		return nil, mcpoauth.ReadError(503, "Action item read incomplete. Retry with narrower filters.")
	}
	rows := []mcpRow{}
	for _, r := range result.Rows {
		if r.Fields["deleted"] != true {
			rows = append(rows, taskItem(r.ID, r.Fields, zone))
		}
	}
	err = p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error { return taskSources(tx, rows[:min(q.Limit, len(rows))], zone) })
	if err != nil {
		return nil, err
	}
	return offsetEnvelope(c.Tenant(), tool, "action_items", filters, rows, offset, q.Limit)
}

func taskSources(tx docstore.TenantReadTx, rows []mcpRow, zone *time.Location) error {
	byID := map[string][]mcpRow{}
	ids := []string{}
	for _, r := range rows {
		if id := mcpString(r, "conversation_id"); id != "" {
			if len(byID[id]) == 0 {
				ids = append(ids, id)
			}
			byID[id] = append(byID[id], r)
		}
	}
	for len(ids) > 0 {
		chunk := ids[:min(len(ids), 100)]
		ids = ids[len(chunk):]
		sources, err := tx.GetMany("conversations", chunk)
		if err != nil {
			return err
		}
		markers, err := tx.GetMany("deleted_conversations", chunk)
		if err != nil {
			return err
		}
		attachTaskTimes(chunk, sources, markers, byID, zone)
	}
	return nil
}

func (p *mcpReads) taskSync(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery, zone *time.Location) (mcpRow, error) {
	const tool = "get_action_items"
	uid := c.Tenant()
	filters := mcpRow{"updated_since": displayStamp(q.Since)}
	scan := docstore.GroupScan{Collection: "action_items", FullDocument: true, Orders: []docstore.ScanOrder{{Field: "updated_at"}}, Filters: []docstore.Filter{{Field: "updated_at", Operator: ">=", Value: *q.Since}}, Limit: min(q.Limit+1, 500)}
	if q.Cursor != "" {
		pos, err := mcpoauth.Position(q.Cursor, uid, tool, filters)
		if err != nil {
			return nil, err
		}
		ts, err := time.Parse(time.RFC3339Nano, mcpString(pos, "ts"))
		id := mcpString(pos, "id")
		if err != nil || !mcpoauth.ValidID(id) {
			return nil, mcpoauth.ReadError(400, "Invalid cursor")
		}
		scan.After, scan.AfterPath = []any{ts}, "users/"+uid+"/action_items/"+id
	}
	out := mcpRow{}
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		items, err := syncTaskItems(rows[:min(len(rows), q.Limit)], zone)
		if err != nil {
			return err
		}
		if err = taskSources(tx, items, zone); err != nil {
			return err
		}
		n, err := admittedRows(items, q.Limit)
		if err != nil {
			return err
		}
		out = mcpRow{"action_items": items[:n]}
		if n < len(items) || len(rows) == scan.Limit {
			last := items[n-1]
			out["next_cursor"] = mcpoauth.ListCursor(uid, tool, filters, mcpRow{"ts": last["updated_at"], "id": last["id"]})
		}
		return nil
	})
	return out, err
}

func syncTaskItems(rows []docstore.ScanRow, zone *time.Location) ([]mcpRow, error) {
	items := []mcpRow{}
	for _, r := range rows {
		id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
		item := taskItem(id, r.Fields, zone)
		stamp, ok := r.Fields["updated_at"].(time.Time)
		if !ok {
			return nil, mcpoauth.ReadError(503, "Invalid task timestamp")
		}
		item["updated_at"] = stamp.In(zone)
		if r.Fields["deleted"] == true {
			item["deleted"] = true
		}
		items = append(items, item)
	}
	return items, nil
}

func attachTaskTimes(chunk []string, sources, markers []docstore.Snapshot, byID map[string][]mcpRow, zone *time.Location) {
	for i, source := range sources {
		if markers[i].Exists || !playback.Active(source.Fields) {
			continue
		}
		t, ok := source.Fields["started_at"].(time.Time)
		if !ok {
			t, ok = source.Fields["created_at"].(time.Time)
		}
		if ok {
			for _, item := range byID[chunk[i]] {
				item["source_started_at"] = t.In(zone)
			}
		}
	}
}
