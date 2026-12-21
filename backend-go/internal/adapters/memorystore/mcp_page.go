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
type memoryResume struct {
	After   memoryPoint `json:"after"`
	Offset  int         `json:"offset"`
	Size    int         `json:"size"`
	Scanned int         `json:"scanned"`
}

func (a memoryPoint) compare(b memoryPoint) int {
	if n := b.Stamp.Compare(a.Stamp); n != 0 {
		return n
	}
	return strings.Compare(a.ID, b.ID)
}

func memoryPosition(q mcpoauth.ReadQuery, uid string, codec *crypt.Codec) (memoryResume, []byte, error) {
	pos := memoryResume{Size: min(200, max(100, 3*q.Limit)), Offset: q.Offset}
	if q.Sort == "updated_desc" || q.Sort == "scoring_desc" {
		pos.Size = min(200, max(10, q.Limit+q.Offset))
	}
	aad, err := json.Marshal(productRow{"owner": uid, "tool": "get_memories", "filters": mcpFilters(q), "review": q.ReviewArchive})
	if err != nil || q.Cursor == "" {
		return pos, aad, err
	}
	raw, e := codec.MCPCursor(q.Cursor, nil, aad)
	if e != nil || json.Unmarshal(raw, &pos) != nil || pos.Size <= 0 || pos.Size > 200 || pos.Offset < 0 || pos.Scanned < 0 || pos.Scanned >= 5000 {
		return pos, nil, mcpoauth.ReadError(400, "Invalid memory cursor. Restart without cursor.")
	}
	return pos, aad, nil
}

// MCPList merges canonical and historical streams inside one read snapshot.
// Audience, filters and the source boundary are sealed in the continuation.
// Never fall back to legacy content when status or deletion authority fails.
func (s *Store) MCPList(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery, codec *crypt.Codec) (map[string]any, error) {
	if codec == nil {
		return nil, mcpoauth.ReadError(503, "Memory privacy checks unavailable.")
	}
	uid := c.Tenant()
	pos, aad, err := memoryPosition(q, uid, codec)
	if err != nil {
		return nil, err
	}
	var out productRow
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, end, older, scanned, e := mixedMemoryWindow(tx, uid, q, pos, codec)
		if e != nil {
			return e
		}
		out, e = presentMemoryWindow(rows, end, older, scanned, q, pos, codec, aad)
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
func memoryStreams(tx docstore.TenantReadTx, uid string, pos memoryResume) ([]sourceRow, memoryPoint, bool, error) {
	var rows []sourceRow
	var end memoryPoint
	size := min(pos.Size, 5000-pos.Scanned)
	for _, src := range []struct{ collection, field string }{{"memory_items", "updated_at"}, {"memories", "updated_at"}, {"memories", "created_at"}} {
		scan := docstore.GroupScan{Collection: src.collection, FullDocument: true, Limit: size, Orders: []docstore.ScanOrder{{Field: src.field, Descending: true}}}
		if pos.After.ID != "" {
			scan.After, scan.AfterPath = []any{pos.After.Stamp}, "users/"+uid+"/"+src.collection+"/"+pos.After.ID
		}
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, end, false, err
		}
		for i, r := range page {
			stamp, ok := date(r.Fields[src.field])
			if !ok {
				continue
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

func mixedMemoryWindow(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, pos memoryResume, codec *crypt.Codec) ([]productRow, memoryPoint, bool, int, error) {
	rows, end, older, err := memoryStreams(tx, uid, pos)
	if err != nil {
		return nil, end, false, 0, err
	}
	if older {
		rows = slices.DeleteFunc(rows, func(r sourceRow) bool { return r.point.compare(end) > 0 })
	}
	if len(rows) > pos.Size {
		rows = rows[:pos.Size]
		end = rows[len(rows)-1].point
		older = true
	}
	var ids []string
	for _, r := range rows {
		if r.legacy {
			ids = append(ids, r.point.ID)
		}
	}
	excluded, err := historicalExclusions(tx, codec, uid, ids)
	if err != nil {
		return nil, end, false, 0, err
	}
	matches := []productRow{}
	for _, r := range rows {
		if r.legacy && excluded[r.point.ID] {
			continue
		}
		item, ok := projectMemory(uid, r, q, codec)
		if ok && mcpMatches(q, item, r.raw) {
			matches = append(matches, item)
		}
	}
	mcpOrder(matches, q.Sort)
	return matches, end, older, len(rows), nil
}

func presentMemoryWindow(rows []productRow, end memoryPoint, older bool, scanned int, q mcpoauth.ReadQuery, pos memoryResume, codec *crypt.Codec, aad []byte) (productRow, error) {
	start := min(pos.Offset, len(rows))
	stop := start
	for left := 52000; stop < len(rows) && stop-start < q.Limit; stop++ {
		b, err := json.Marshal(rows[stop])
		if err != nil {
			return nil, err
		}
		left -= len(b) + strings.Count(string(b), "\"") + 2
		if left < 0 {
			break
		}
	}
	if start == stop && start < len(rows) {
		return nil, mcpoauth.ReadError(400, "Memory exceeds the serialized response budget.")
	}
	more := stop < len(rows)
	older = older && pos.Scanned+max(scanned, 1) < 5000
	out := productRow{"memories": rows[start:stop], "returned_count": stop - start, "has_more": more || older, "offset": pos.Offset, "limit": q.Limit, "more_in_window": more, "more_in_window_known": true, "sort": q.Sort, "scanned_count": scanned, "matched_count": len(rows), "source_window_start": pos.Scanned, "source_window_limit": pos.Size, "scan_truncated": older, "include_activity": q.Activity, "include_sensitive": q.Sensitive, "coverage": "Bounded newest-updated source window. Follow next_cursor for older records."}
	if !more && !older {
		return out, nil
	}
	switch {
	case more && (q.Sort == "updated_desc" || q.Sort == "scoring_desc"):
		last := rows[stop-1]
		pos.After = memoryPoint{memoryTime(last, "updated_at"), fields(last).text("id")}
		pos.Scanned += stop
		pos.Offset = 0
	case more:
		pos.Offset = stop
	default:
		pos.After = end
		pos.Offset = max(0, pos.Offset-len(rows))
		pos.Scanned += max(scanned, 1)
	}
	encoded, err := json.Marshal(pos)
	if err != nil {
		return nil, err
	}
	token, err := codec.MCPCursor("", encoded, aad)
	if err != nil {
		return nil, err
	}
	out["next_cursor"] = string(token)
	return out, nil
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
		for i, d := range docs {
			if d.Exists {
				excluded[ids[i]] = true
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
