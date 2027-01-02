package main

import (
	"cmp"
	"maps"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	screenTool  = "get_screen_activity"
	screenClock = "2006-01-02 15:04:05.000"
	screenCap   = 5000
)

// scanMCP reads at most count documents, including invisible rows. Callers
// reserve one lookahead slot so reaching a cap never certifies completeness.
func scanMCP(tx docstore.TenantReadTx, scan docstore.GroupScan, count int) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	for len(rows) < count {
		scan.Limit = min(501, count-len(rows))
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func screenScan(uid string, q mcpoauth.ReadQuery) (docstore.GroupScan, mcpRow, error) {
	scan := docstore.GroupScan{Collection: "screen_activity", Orders: []docstore.ScanOrder{{Field: "timestamp"}}, Fields: strings.Fields("timestamp appName windowTitle clientDeviceId deviceName" + mcpVisibility)}
	filters := mcpRow{"start": mcpoauth.ISOStamp(q.Start), "end": mcpoauth.ISOStamp(q.End), "app": nil, "group_by": q.GroupBy}
	if q.Zone != "UTC" {
		filters["timezone"] = q.Zone
	}
	if q.Start != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "timestamp", Operator: ">=", Value: q.Start.Format(screenClock)})
	}
	if q.End != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "timestamp", Operator: "<=", Value: q.End.Format(screenClock)})
	}
	if q.App != "" {
		filters["app"] = q.App
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "appName", Operator: "==", Value: q.App})
	}
	if q.Aggregate || q.GroupBy != "none" {
		return scan, filters, nil
	}
	scan.Fields = append(scan.Fields, "ocrText")
	if q.Cursor != "" {
		pos, err := mcpoauth.Position(q.Cursor, uid, screenTool, filters)
		if err != nil {
			return scan, nil, err
		}
		id, ts := mcpString(pos, "id"), mcpString(pos, "ts")
		if !mcpoauth.ValidID(id) || ts == "" {
			return scan, nil, mcpoauth.ReadError(400, "Invalid cursor")
		}
		scan.AfterPath = "users/" + uid + "/screen_activity/" + id
		scan.After = []any{ts}
	}
	return scan, filters, nil
}

func screenPage(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery) (mcpRow, error) {
	scan, filters, err := screenScan(uid, q)
	if err != nil {
		return nil, err
	}
	limit := q.Limit
	grouped := q.Aggregate || q.GroupBy != "none"
	if grouped {
		limit = screenCap
	}
	docs, err := scanMCP(tx, scan, limit+1)
	if err != nil {
		return nil, err
	}
	zone, err := time.LoadLocation(q.Zone)
	if err != nil {
		return nil, err
	}
	more := len(docs) > limit
	rows := []mcpRow{}
	for _, doc := range docs[:min(limit, len(docs))] {
		r := doc.Fields
		if !visibleMCPRow(r) {
			continue
		}
		r["id"] = path.Base(doc.Path)
		r["raw"] = r["timestamp"]
		if q.LocalTime {
			t, e := time.Parse(screenClock, mcpString(r, "timestamp"))
			if e != nil {
				return nil, mcpoauth.ReadError(503, "Invalid activity timestamp")
			}
			local := t.In(zone)
			r["timestamp"] = mcpoauth.ISOStamp(&local)
		}
		rows = append(rows, r)
	}
	if grouped {
		return screenGroups(rows, q, more), nil
	}
	return screenRows(rows, uid, filters, more)
}

func screenRows(rows []mcpRow, uid string, filters mcpRow, more bool) (mcpRow, error) {
	clean := []mcpRow{}
	for _, r := range rows {
		clean = append(clean, mcpRow{"id": r["id"], "timestamp": r["timestamp"], "app_name": r["appName"], "window_title": r["windowTitle"], "ocr_text": r["ocrText"]})
	}
	n, err := admittedRows(clean, len(clean))
	if err != nil {
		return nil, err
	}
	out := mcpRow{"screen_activity": clean[:n]}
	if n < len(rows) || more {
		if n == 0 {
			return nil, mcpoauth.ReadError(503, "Activity page unavailable")
		}
		last := rows[n-1]
		out["next_cursor"] = mcpoauth.ListCursor(uid, screenTool, filters, mcpRow{"id": last["id"], "ts": last["raw"], "app": last["appName"]})
		if n < len(rows) {
			out["has_more"] = true
			out["truncated_by"] = "response_size"
		}
	}
	return out, nil
}

type activityBucket struct {
	count, seconds int
	first, last    string
	titles         map[string]int
}

func screenLabel(r mcpRow, group string, local bool) string {
	if group == "app" {
		return cmp.Or(mcpString(r, "appName"), "Unknown")
	}
	stamp := mcpString(r, "timestamp")
	if group == "day" {
		return stamp[:min(len(stamp), 10)]
	}
	if local {
		t, err := time.Parse(time.RFC3339Nano, stamp)
		if err == nil {
			return t.Format("2006-01-02T15:00:00-07:00")
		}
	}
	return stamp[:min(len(stamp), 13)] + ":00"
}

func activityBuckets(rows []mcpRow, group string, local bool) map[string]*activityBucket {
	buckets := map[string]*activityBucket{}
	var prevApp, prevKey string
	var prev time.Time
	for _, r := range rows {
		app := cmp.Or(mcpString(r, "appName"), "Unknown")
		key := screenLabel(r, group, local)
		stamp := mcpString(r, "timestamp")
		b := buckets[key]
		if b == nil {
			b = &activityBucket{first: stamp, titles: map[string]int{}}
			buckets[key] = b
		}
		b.last = stamp
		b.count++
		if title := mcpString(r, "windowTitle"); title != "" {
			b.titles[title]++
		}
		t, err := time.Parse(screenClock, mcpString(r, "raw"))
		if gap := t.Sub(prev); err == nil && prevApp == app && prevKey == key && gap >= 0 && gap <= 300*time.Second {
			b.seconds += int(gap / time.Second)
		}
		prevApp, prevKey, prev = app, key, t
	}
	return buckets
}

func screenCoverage(rows []mcpRow, more, legacy bool) mcpRow {
	out := mcpRow{"row_limit": screenCap, "truncated": more, "first_observed_at": nil, "last_observed_at": nil, "capture_completeness": "unknown"}
	if len(rows) > 0 {
		out["first_observed_at"] = rows[0]["timestamp"]
		out["last_observed_at"] = rows[len(rows)-1]["timestamp"]
	}
	byID := map[string]mcpRow{}
	for _, r := range rows {
		id := cmp.Or(mcpString(r, "clientDeviceId"), mcpString(r, "deviceName"), "unknown")
		if byID[id] == nil {
			byID[id] = mcpRow{"device_id": id, "first_observed_at": r["timestamp"], "synced_through": nil}
		}
		byID[id]["last_observed_at"] = r["timestamp"]
	}
	devices := []mcpRow{}
	for _, id := range slices.Sorted(maps.Keys(byID)) {
		devices = append(devices, byID[id])
	}
	out["devices"] = devices
	if legacy {
		out["source"] = "synced_screen_activity"
	} else {
		out["scanned_count"] = len(rows)
		out["complete_window"] = false
		out["query_complete"] = !more
	}
	return out
}

func screenGroups(rows []mcpRow, q mcpoauth.ReadQuery, more bool) mcpRow {
	group := q.GroupBy
	if q.Aggregate {
		group = "app"
	}
	coverage := screenCoverage(rows, more, q.Aggregate && q.App == "")
	buckets := activityBuckets(rows, group, q.LocalTime)
	labels := slices.Sorted(maps.Keys(buckets))
	if group == "app" {
		slices.SortStableFunc(labels, func(a, b string) int { return cmp.Compare(buckets[b].count, buckets[a].count) })
	}
	apps := mcpRow{}
	results := []mcpRow{}
	for _, label := range labels {
		b := buckets[label]
		titles := slices.Sorted(maps.Keys(b.titles))
		slices.SortStableFunc(titles, func(a, c string) int { return cmp.Compare(b.titles[c], b.titles[a]) })
		titles = titles[:min(10, len(titles))]
		if q.Aggregate {
			apps[label] = mcpRow{"count": b.count, "first_seen": b.first, "last_seen": b.last, "window_titles": append([]string{}, titles...)}
			continue
		}
		top := []mcpRow{}
		for _, title := range titles {
			top = append(top, mcpRow{"title": title, "count": b.titles[title]})
		}
		results = append(results, mcpRow{group: label, "count": b.count, "first_seen": b.first, "last_seen": b.last, "top_titles": top, "estimated_observation_seconds": b.seconds})
	}
	if q.Aggregate {
		return mcpRow{"apps": apps, "total_screenshots": len(rows), "coverage": coverage}
	}
	out := mcpRow{"group_by": group, "buckets": results, "timezone": q.Zone, "coverage": coverage, "aggregation_scope": "whole_window"}
	if more {
		out["aggregation_scope"] = "bounded_window"
	}
	if q.Cursor != "" {
		out["note"] = "cursor ignored; aggregate covers queried synced observations"
	}
	return out
}
