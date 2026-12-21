package memorystore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Natural-order pages fetch only the remaining slots, for at most the two
// rounds allowed by the hosted request budget. No count or prefix rescan.
func (s *Store) mcpNaturalPage(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (productRow, error) {
	uid := c.Tenant()
	scan := docstore.GroupScan{Collection: "memory_items", Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, FullDocument: true}
	if q.Offset+q.Limit > 500 {
		return nil, mcpoauth.ReadError(400, "Use a cursor to page older memories.")
	}
	if q.Cursor != "" {
		p, err := mcpoauth.Position(q.Cursor, uid, "get_memories", mcpFilters(q))
		if err != nil {
			return nil, err
		}
		ts, err := time.Parse(time.RFC3339Nano, fields(p).text("ts"))
		id := fields(p).text("id")
		if err != nil || !mcpoauth.ValidID(id) {
			return nil, mcpoauth.ReadError(400, "Invalid cursor")
		}
		scan.After, scan.AfterPath = []any{ts}, "users/"+uid+"/memory_items/"+id
	}
	var out productRow
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		out, err = naturalMemoryRows(tx, uid, q, scan)
		return err
	})
	return out, err
}

func naturalMemoryRows(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, scan docstore.GroupScan) (productRow, error) {
	rows := []productRow{}
	var next productRow
	scanned := 0
	for round := 0; round < 2 && len(rows) < q.Limit+q.Offset; round++ {
		scan.Limit = q.Limit + q.Offset - len(rows)
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		scanned += len(page)
		for _, r := range page {
			id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
			if row, ok := mcpMemory(uid, id, r.Fields, q); ok && mcpMatches(q, row, r.Fields) {
				rows = append(rows, row)
			}
		}
		if len(page) < scan.Limit {
			next = nil
			break
		}
		last := page[len(page)-1]
		scan, err = scan.AfterRow(last)
		if err != nil {
			return nil, err
		}
		next = productRow{"ts": memoryTime(last.Fields, "updated_at").UTC().Format(time.RFC3339Nano), "id": last.Path[strings.LastIndexByte(last.Path, '/')+1:]}
	}
	rows = rows[min(len(rows), q.Offset):]
	if len(rows) == 0 && next != nil {
		return nil, mcpoauth.ReadError(503, "Memory scan incomplete. Narrow the request.")
	}
	out := productRow{"memories": rows, "returned_count": len(rows), "has_more": next != nil, "scanned_count": scanned, "offset": q.Offset, "limit": q.Limit, "sort": q.Sort, "include_activity": q.Activity, "include_sensitive": q.Sensitive}
	out["more_in_window"], out["more_in_window_known"] = false, next == nil
	out["scan_truncated"] = next != nil && len(rows) < q.Limit
	if next != nil {
		out["next_cursor"] = mcpoauth.ListCursor(uid, "get_memories", mcpFilters(q), next)
	}
	return out, nil
}
