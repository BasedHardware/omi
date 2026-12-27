package main

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const recapTool = "get_daily_summaries"

func (p *mcpReads) recapPage(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpRow, error) {
	filters := mcpRow{"start": nil, "end": nil}
	if q.Start != nil {
		filters["start"] = q.StartDay
	}
	if q.End != nil {
		filters["end"] = q.EndDay
	}
	if q.LocalTime {
		filters["timezone"] = q.Zone
	}
	if q.Fields != nil {
		filters["fields"] = q.Fields
	}
	uid := c.Tenant()
	offset, err := mcpoauth.Offset(q, uid, recapTool, filters)
	if err != nil {
		return nil, err
	}
	include := false
	if slices.Contains(c.Principal().Scopes, "memories.read") {
		include, err = p.CanReadMemory(ctx, c)
		if err != nil {
			return nil, err
		}
	}
	loc, err := time.LoadLocation(q.Zone)
	if err != nil {
		return nil, err
	}
	var rows []mcpRow
	err = p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		rows, e = recapRows(tx, q, loc, offset, include)
		return e
	})
	if err != nil {
		return nil, err
	}
	if q.Fields != nil {
		keep := q.Fields
		if len(keep) == 0 {
			keep = []string{"id", "status"}
		}
		for i, row := range rows {
			rows[i] = mcpoauth.Project(row, keep, "date")
		}
	}
	n, err := admittedRows(rows, q.Limit)
	if err != nil {
		return nil, err
	}
	out := mcpRow{"daily_summaries": rows[:n]}
	if n < len(rows) {
		out["next_cursor"] = mcpoauth.ListCursor(uid, recapTool, filters, mcpRow{"offset": offset + n})
		if n < q.Limit {
			out["has_more"] = true
			out["truncated_by"] = "response_size"
		}
	}
	return out, nil
}

// Bounded windows advance by calendar day, even across a missing recap or
// DST transition. An open-ended query advances by visible stored row.
func recapDates(q mcpoauth.ReadQuery, zone *time.Location, offset int) []string {
	days := []string{}
	if q.Start != nil && q.End != nil {
		end := q.End.In(zone).AddDate(0, 0, -offset)
		for d := end; !d.Before(*q.Start) && len(days) <= q.Limit; d = d.AddDate(0, 0, -1) {
			days = append(days, d.Format(time.DateOnly))
		}
	}
	return days
}

func recapScan(q mcpoauth.ReadQuery, days []string, include bool) docstore.GroupScan {
	fields := "id date headline overview day_emoji created_at window_start window_end status generated_at covers_until coverage_basis read_contract_version action_items_coverage stats highlights action_items unresolved_questions decisions_made knowledge_nuggets locations conversation_refs"
	if include {
		fields += " memories_learned memories_learned_coverage"
	}
	scan := docstore.GroupScan{Collection: "daily_summaries", Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true, Fields: strings.Fields(fields + mcpVisibility)}
	start, end := q.StartDay, q.EndDay
	if len(days) > 0 {
		start = days[len(days)-1]
		newest, err := time.Parse(time.DateOnly, days[0])
		if err != nil {
			return docstore.GroupScan{}
		}
		end = newest.AddDate(0, 0, 8).Format(time.DateOnly)
		// Date-bounded pages are assembled by calendar day below. Read dates
		// and document IDs ascending to select the first document on ties.
		scan.Orders[0].Descending = false
		scan.DocumentIDDescending = false
	}
	if start != "" {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "date", Operator: ">=", Value: start})
	}
	if end != "" {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "date", Operator: "<=", Value: end})
	}
	return scan
}

func loadRecaps(tx docstore.TenantReadTx, scan docstore.GroupScan, need int) ([]mcpRow, error) {
	rows := []mcpRow{}
	for budget := 1000; budget > 0; {
		scan.Limit = min(100, budget, need-len(rows))
		docs, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		for _, doc := range docs {
			if visibleMCPRow(doc.Fields) {
				rows = append(rows, doc.Fields)
			}
		}
		if len(docs) < scan.Limit || len(rows) == need {
			return rows, nil
		}
		budget -= len(docs)
		scan, err = scan.AfterRow(docs[len(docs)-1])
		if err != nil {
			return nil, err
		}
	}
	return nil, mcpoauth.ReadError(503, "Recap scan exceeds the read budget")
}

func recapRows(tx docstore.TenantReadTx, q mcpoauth.ReadQuery, zone *time.Location, offset int, include bool) ([]mcpRow, error) {
	days := recapDates(q, zone, offset)
	bounded := q.Start != nil && q.End != nil
	if bounded && len(days) == 0 {
		return []mcpRow{}, nil
	}
	need := offset + q.Limit + 1
	if bounded {
		need = 1001
	}
	raw, err := loadRecaps(tx, recapScan(q, days, include), need)
	if err != nil {
		return nil, err
	}
	if !bounded {
		raw = raw[min(offset, len(raw)):]
		days = storedDays(raw)
	}
	byDay, status, err := recapIndex(tx, raw, days)
	if err != nil {
		return nil, err
	}
	budget := 5001
	rows := []mcpRow{}
	for i, day := range days {
		if i == q.Limit {
			return append(rows, nil), nil
		}
		date, e := time.ParseInLocation(time.DateOnly, day, zone)
		if e != nil {
			return nil, mcpoauth.ReadError(503, "Invalid recap date")
		}
		count, e := recordingCount(tx, date, &budget)
		if e != nil {
			return nil, e
		}
		r := byDay[day]
		if !bounded {
			r = raw[i]
		}
		if r == nil {
			rows = append(rows, missingRecap(date, q.Now.In(zone), status[day], count, byDay))
			continue
		}
		row, ok := usercontentstore.MCPRecap(r, include)
		if !ok {
			return nil, mcpoauth.ReadError(503, "Recap unavailable")
		}
		recapStats(row, count, zone)
		rows = append(rows, row)
	}
	return rows, nil
}

func recordingCount(tx docstore.TenantReadTx, date time.Time, budget *int) (int, error) {
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields("started_at discarded recording pre_pairing_quarantined home_hidden_reason deleted"), Orders: []docstore.ScanOrder{{Field: "started_at"}}, Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: date}, {Field: "started_at", Operator: "<", Value: date.AddDate(0, 0, 1)}}}
	docs, err := scanMCP(tx, scan, *budget)
	if err != nil {
		return 0, err
	}
	*budget -= max(1, len(docs))
	if *budget <= 0 {
		return 0, mcpoauth.ReadError(503, "Recording count exceeds the read budget")
	}
	count := 0
	for _, d := range docs {
		r := d.Fields
		if r["discarded"] == false && r["recording"] != true && r["deleted"] != true && !playback.Quarantined(r) {
			count++
		}
	}
	return count, nil
}

func missingRecap(date, now time.Time, status string, count int, byDay map[string]mcpRow) mcpRow {
	day := date.Format(time.DateOnly)
	row := mcpRow{"date": day, "generated_at": nil, "timezone": date.Location().String(), "status": status}
	switch {
	case slices.Contains([]string{"pending", "failed", "no_recordings"}, status):
	case day >= now.Format(time.DateOnly):
		row["status"] = "pending"
	case count == 0:
		row["status"] = "no_recordings"
	default:
		row["status"] = "not_generated"
		if date.AddDate(0, 0, 3).Format(time.DateOnly) >= now.Format(time.DateOnly) {
			row["status"] = "pending_next_recap"
		}
		for i := 1; i <= 8; i++ {
			next := date.AddDate(0, 0, i).Format(time.DateOnly)
			r := byDay[next]
			start, ok := usercontentstore.RecapTime(r["window_start"])
			if ok && (r["status"] == nil || r["status"] == "generated") && start.Before(date.AddDate(0, 0, 1).Add(-time.Microsecond)) {
				row["status"] = "covered_by_later_recap"
				row["covered_by_date"] = next
				break
			}
		}
	}
	return row
}

func recapStats(row mcpRow, count int, zone *time.Location) {
	row["timezone"] = zone.String()
	if row["status"] == nil {
		row["status"] = "generated"
	}
	if _, ok := row["generated_at"]; !ok {
		row["generated_at"] = row["created_at"]
	}
	if row["status"] != "generated" {
		row["generated_at"] = nil
	}
	if row["covers_until"] == nil {
		row["covers_until"] = row["generated_at"]
	}
	if row["coverage_basis"] == nil {
		row["coverage_basis"] = "generation_time_upper_bound; late arrivals not included"
		if row["generated_at"] == nil {
			row["coverage_basis"] = "unavailable; no generated summary"
		}
	}
	stats, ok := row["stats"].(mcpRow)
	if !ok {
		stats = mcpRow{}
		row["stats"] = stats
	}
	if row["window_start"] != nil {
		stats["conversation_count_basis"] = "non_discarded_started_in_recap_window"
		stats["conversations_started_in_local_day"] = count
	} else {
		stats["conversation_count_basis"] = "non_discarded_started_in_local_day"
		stats["total_conversations"] = count
	}
	actions, ok := row["action_items"].([]mcpRow)
	if !ok {
		actions = []mcpRow{}
		row["action_items"] = actions
	}
	for _, item := range actions {
		item["source"] = "unknown"
		if item["source_conversation_id"] != nil {
			item["source"] = "conversation"
		}
	}
	if row["read_contract_version"] != int64(2) {
		row["action_items_coverage"] = "legacy_conversation_subset; created-in-window items may be omitted"
		stats["stored_action_items_created"] = stats["action_items_created"]
		minutes, valid := stats["watching_minutes"].(int64)
		if !valid {
			minutes = 0
		}
		stats["reported_device_watching_minutes"] = stats["watching_minutes"]
		stats["watching_minutes"] = min(1440, max(0, minutes))
		stats["watching_minutes_basis"] = "legacy_device_counter_sum_clamped; interval union unavailable"
		stats["watching_coverage"] = "unknown"
	} else if row["action_items_coverage"] == nil {
		row["action_items_coverage"] = "created_in_window"
	}
	stats["action_items_created"] = len(actions)
	stats["action_items_count"] = len(actions)
	stats["reported_device_watching_minutes_basis"] = "Device-reported time with screen monitoring switched on, summed across devices. Includes idle time and can reach 1440 minutes per device. Use watching_minutes for observed activity."
	localizeRecap(row, zone)
}

func localizeRecap(row mcpRow, zone *time.Location) {
	for key, value := range row {
		// Python localize_timestamps only converts timestamp-named fields.
		// Labels, window bounds and prose keep their stored representation.
		if strings.HasSuffix(key, "_at") {
			if stamp, ok := usercontentstore.RecapTime(value); ok {
				row[key] = mcpoauth.ISOTime(stamp.In(zone))
			}
			continue
		}
		switch v := value.(type) {
		case []mcpRow:
			for _, item := range v {
				localizeRecap(item, zone)
			}
		case mcpRow:
			localizeRecap(v, zone)
		}
	}
}

func recapIndex(tx docstore.TenantReadTx, raw []mcpRow, days []string) (map[string]mcpRow, map[string]string, error) {
	byDay := map[string]mcpRow{}
	for _, r := range raw {
		date := mcpString(r, "date")
		if byDay[date] == nil {
			byDay[date] = r
		}
	}
	var missing []string
	for _, day := range days {
		if byDay[day] == nil {
			missing = append(missing, day)
		}
	}
	statuses, err := tx.GetMany("daily_summary_generation", missing)
	if err != nil {
		return nil, nil, err
	}
	status := map[string]string{}
	for i, doc := range statuses {
		status[missing[i]] = mcpString(doc.Fields, "status")
	}
	return byDay, status, nil
}

func storedDays(rows []mcpRow) []string {
	days := make([]string, len(rows))
	for i, r := range rows {
		days[i] = mcpString(r, "date")
	}
	return days
}
