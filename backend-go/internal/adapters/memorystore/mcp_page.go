package memorystore

import (
	"context"
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type memoryPoint struct {
	Stamp time.Time `json:"ts"`
	ID    string    `json:"id"`
}

func (a memoryPoint) compare(b memoryPoint) int {
	if n := b.Stamp.Compare(a.Stamp); n != 0 {
		return n
	}
	return strings.Compare(a.ID, b.ID)
}

// MCPList merges canonical and historical streams inside one read snapshot.
// Audience, filters and the source boundary are sealed in the continuation.
// Never fall back to legacy content when status or deletion authority fails.
func (s *Store) MCPList(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery, codec *crypt.Codec, cursors MCPCursors) (map[string]any, error) {
	if codec == nil {
		return nil, mcpoauth.ReadError(503, "Memory privacy checks unavailable.")
	}
	uid := c.Tenant()
	pos, err := cursors.position(q, uid)
	if err != nil {
		return nil, err
	}
	var out productRow
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		page, e := mixedMemoryWindow(tx, uid, q, pos, codec)
		if e != nil {
			return e
		}
		out, e = cursors.present(uid, page, q, pos)
		return e
	})
	return out, err
}

type sourceRow struct {
	point  memoryPoint
	raw    productRow
	legacy bool
}

// Each stream is ordered by descending timestamp and ascending document id.
// An early legacy record without updated_at participates only in created_at.
// Stop at the newest full stream's tail so no unseen row can precede a cursor.
func memoryStreams(tx docstore.TenantReadTx, uid string, pos memoryResume, size int, budget *int) ([]sourceRow, memoryPoint, bool, error) {
	var rows []sourceRow
	var end memoryPoint
	for i, src := range []struct{ collection, field string }{{"memory_items", "updated_at"}, {"memories", "updated_at"}, {"memories", "created_at"}} {
		if pos.Done[i] {
			continue
		}
		after := pos.After[i]
		scan := docstore.GroupScan{Collection: src.collection, FullDocument: true, Limit: size, Orders: []docstore.ScanOrder{{Field: src.field, Descending: true}}}
		scan = memoryAfter(scan, uid, after)
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, end, false, err
		}
		*budget -= max(1, len(page))
		for i, r := range page {
			stamp, ok := date(r.Fields[src.field])
			if !ok {
				return nil, end, false, mcpoauth.ReadError(503, "Memory timestamp unavailable.")
			}
			point := memoryPoint{stamp, r.Path[strings.LastIndexByte(r.Path, '/')+1:]}
			if i+1 == size && (end.ID == "" || point.compare(end) < 0) {
				end = point
			}
			if src.field == "created_at" && r.Fields["updated_at"] != nil {
				continue
			}
			rows = append(rows, sourceRow{point, r.Fields, src.collection == "memories"})
		}
	}
	slices.SortStableFunc(rows, func(a, b sourceRow) int { return a.point.compare(b.point) })
	return rows, end, end.ID != "", nil
}

type memoryPage struct {
	rows    []productRow
	end     memoryPoint
	older   bool
	scanned int
}

// Window offsets count visible source records before MCP activity and sensitivity
// filters. Sparse ordering needs a complete bounded result, never a sorted prefix.
func mixedMemoryWindow(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, pos memoryResume, codec *crypt.Codec) (memoryPage, error) {
	page := memoryPage{rows: []productRow{}}
	read := newMemoryRead()
	target := min(5000, pos.Window+pos.Size)
	if pos.Sparse {
		target = 5000
	}
	for round := 1; page.scanned < target; round++ {
		size := min(200, target-page.scanned, read.budget/6)
		if size == 0 {
			return page, mcpoauth.ReadError(503, "Memory read budget exhausted. Narrow the query.")
		}
		rows, end, older, err := memoryStreams(tx, uid, pos, size, &read.budget)
		if err != nil {
			return page, err
		}
		if older {
			rows = slices.DeleteFunc(rows, func(r sourceRow) bool { return r.point.compare(end) > 0 })
		}
		if len(rows) > size {
			rows = rows[:size]
			end = rows[len(rows)-1].point
			older = true
		}
		if err = page.collect(tx, uid, q, pos.Window, rows, codec, &read); err != nil {
			return page, err
		}
		page.end, page.older = end, older
		// Like Python's budgeted keyset page, allow one refill. The cursor
		// still advances past the raw tail if both windows were hidden.
		if !older || pos.Natural && (round == 2 || len(page.rows) >= pos.Offset+q.Limit) {
			break
		}
		pos.advance(end)
	}
	mcpOrder(page.rows, q.Sort)
	return page, nil
}

func (pos *memoryResume) advance(end memoryPoint) {
	for i, p := range pos.After {
		if !pos.Done[i] && (p.ID == "" || p.compare(end) < 0) {
			pos.After[i] = end
		}
	}
}

func (page *memoryPage) collect(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, skip int, rows []sourceRow, codec *crypt.Codec, read *memoryRead) error {
	ids := legacyIDs(rows)
	read.budget -= 3 * len(ids)
	excluded, err := historicalExclusions(tx, codec, uid, ids)
	if err != nil {
		return err
	}
	candidates := memoryCandidates(uid, q, rows, excluded, codec)
	visible, err := read.visible(tx, candidates)
	if err != nil {
		return err
	}
	for _, v := range visible {
		r, item := v.source, v.item
		page.scanned++
		if page.scanned > skip && mcpMatches(q, item, r.raw) {
			if q.HostedMemory {
				enrichMemory(item, r, q)
				if q.ExcludeBackfill && item["is_backfill"] == true {
					continue
				}
			}
			page.rows = append(page.rows, item)
		}
	}
	return nil
}

func legacyIDs(rows []sourceRow) []string {
	var ids []string
	for _, r := range rows {
		if r.legacy {
			ids = append(ids, r.point.ID)
		}
	}
	return ids
}

func (c MCPCursors) present(uid string, page memoryPage, q mcpoauth.ReadQuery, pos memoryResume) (productRow, error) {
	rows := page.rows
	if q.Fields != nil {
		// Keep the original page intact for natural cursor timestamps.
		rows = slices.Clone(rows)
		for i, row := range rows {
			rows[i] = mcpoauth.Project(row, q.Fields, "id")
		}
	}
	start := min(pos.Offset, len(rows))
	stop, err := memoryPageEnd(rows, start, q.Limit)
	if err != nil {
		return nil, err
	}
	more := stop < len(rows)
	older := page.older && page.scanned < 5000
	out := productRow{"memories": rows[start:stop], "returned_count": stop - start, "has_more": more || older, "offset": pos.Offset, "limit": q.Limit, "more_in_window": more, "more_in_window_known": true, "sort": q.Sort, "scanned_count": max(0, page.scanned-pos.Window), "matched_count": len(rows), "source_window_start": pos.Window, "source_window_limit": pos.Size, "scan_truncated": older, "include_activity": q.Activity, "include_sensitive": q.Sensitive, "coverage": "Bounded newest-updated source window. Follow next_cursor for older records."}
	if q.HostedMemory {
		out["effective_limit"] = q.Limit
		if more && stop-start < q.Limit {
			out["truncated_by"] = "response_size"
		}
	}
	if !more && !older {
		return out, nil
	}
	next, err := c.next(uid, page, q, pos, stop)
	if err != nil {
		return nil, err
	}
	token := mcpoauth.ListCursor(uid, "get_memories", mcpFilters(q), next)
	if token == "" || len(token) > 4096 {
		return nil, mcpoauth.ReadError(503, "Memory continuation unavailable.")
	}
	out["next_cursor"] = token
	return out, nil
}

func memoryPageEnd(rows []productRow, start, limit int) (int, error) {
	stop := start
	for left := 52000; stop < len(rows) && stop-start < limit; stop++ {
		b, err := json.Marshal(rows[stop])
		if err != nil {
			return 0, err
		}
		left -= len(b) + strings.Count(string(b), "\"") + strings.Count(string(b), "\\") + 2
		if left < 0 {
			break
		}
	}
	if start == stop && start < len(rows) {
		return 0, mcpoauth.ReadError(400, "Memory exceeds the serialized response budget.")
	}
	return stop, nil
}

func (c MCPCursors) next(uid string, page memoryPage, q mcpoauth.ReadQuery, pos memoryResume, stop int) (productRow, error) {
	if !pos.Natural {
		next := productRow{"offset": stop}
		if stop == len(page.rows) {
			next["offset"] = 0
			pos.Window = page.scanned
		}
		if pos.Window > 0 {
			next["window"], next["window_limit"] = pos.Window, pos.Size
		}
		return next, nil
	}
	end := page.end
	if stop < len(page.rows) {
		last := page.rows[stop-1]
		end = memoryPoint{memoryTime(last, "updated_at"), fields(last).text("id")}
	}
	pos.advance(end)
	token, err := c.seal(uid, pos, q.Now)
	if err != nil {
		return nil, err
	}
	next := productRow{"uml": token}
	if pos.Offset > stop {
		next["offset"] = pos.Offset - stop
	}
	return next, nil
}

func historicalExclusions(tx docstore.TenantReadTx, codec *crypt.Codec, uid string, ids []string) (map[string]bool, error) {
	excluded := map[string]bool{}
	for _, collection := range []string{"memory_items", "memory_deletion_receipts", "memory_historical_overrides"} {
		keys := make([]string, len(ids))
		for i, id := range ids {
			keys[i] = id
			if collection == "memory_deletion_receipts" {
				keys[i] = fmt.Sprintf("receipt_%x", codec.Sign([]byte("memory-privacy-receipt.v2\n"+uid+"\n"+id)))
			}
		}
		docs, err := tx.GetMany(collection, keys)
		if err != nil {
			return nil, err
		}
		for i, id := range ids {
			if docs[i].Exists {
				excluded[id] = true
			}
		}
	}
	return excluded, nil
}

func projectMemory(uid string, r sourceRow, q mcpoauth.ReadQuery, codec *crypt.Codec) (productRow, bool) {
	if !r.legacy {
		return mcpMemory(uid, r.point.ID, r.raw, q)
	}
	f := fields(r.raw)
	if !legacyVisible(uid, r.point.ID, f) {
		return nil, false
	}
	content := f.text("content")
	if f["data_protection_level"] == "enhanced" {
		data, err := codec.Open(uid, content)
		if err != nil {
			return nil, false
		}
		content = string(data)
	}
	created, ok := date(f["created_at"])
	if !ok || strings.TrimSpace(content) == "" {
		return nil, false
	}
	return productRow{"id": r.point.ID, "content": content, "category": f.text("category"), "created_at": created, "updated_at": r.point.Stamp, "memory_tier": "long_term", "manually_added": f.flag("manually_added"), "reviewed": f.flag("reviewed"), "source_at": nil, "extracted_at": nil}, true
}

func legacyVisible(uid, id string, f fields) bool {
	if f["uid"] != nil && f["uid"] != uid || f["id"] != nil && f["id"] != id {
		return false
	}
	if f["status"] != nil && f["status"] != "active" || f["source_state"] != nil && f["source_state"] != "active" {
		return false
	}
	if f["visibility"] == nil {
		f["visibility"] = "public"
	}
	if !allowedMCPPolicy(f) {
		return false
	}
	if f["data_protection_level"] != nil && !f.enum("data_protection_level", "standard enhanced none") {
		return false
	}
	for _, k := range []string{"hidden", "deleted", "is_locked", "suppressed", "pre_pairing_quarantined", "chat_deleted"} {
		if f[k] != nil && f[k] != false {
			return false
		}
	}
	if f["sensitivity_labels"] != nil && (!stringList(f["sensitivity_labels"]) || len(mcpLabels(f)) != 0) {
		return false
	}
	return f["home_hidden_reason"] != "pre_account_untrusted_capture" && f["user_review"] != false && f["invalid_at"] == nil && f["superseded_by"] == nil
}

func memoryAfter(scan docstore.GroupScan, uid string, after memoryPoint) docstore.GroupScan {
	if after.ID != "" {
		scan.After, scan.AfterPath = []any{after.Stamp}, "users/"+uid+"/"+scan.Collection+"/"+after.ID
	}
	return scan
}

func memoryCandidates(uid string, q mcpoauth.ReadQuery, rows []sourceRow, excluded map[string]bool, codec *crypt.Codec) []mcpProjection {
	var candidates []mcpProjection
	for _, r := range rows {
		if r.legacy && excluded[r.point.ID] {
			continue
		}
		item, ok := projectMemory(uid, r, q, codec)
		if !ok {
			continue
		}
		var refs []string
		if r.legacy {
			refs, ok = historicalLinks(uid, r, codec)
			if !ok {
				continue
			}
		}
		candidates = append(candidates, mcpProjection{source: r, item: item, refs: refs})
	}
	return candidates
}
