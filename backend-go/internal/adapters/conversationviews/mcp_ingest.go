package conversationviews

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type ingestPosition struct {
	V       int        `json:"v"`
	Started time.Time  `json:"query_started"`
	Pin     *time.Time `json:"pin,omitempty"`
	Stamp   time.Time  `json:"ts"`
	ID      string     `json:"id"`
}

func (s *Store) mcpIngest(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpDoc, error) {
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	uid := c.Tenant()
	aad, err := ingestAudience(uid, q)
	if err != nil {
		return nil, err
	}
	pos := ingestPosition{V: 1, Started: q.Now.UTC()}
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields(mcpCardMask), Orders: []docstore.ScanOrder{{Field: "arrival_at"}}, Filters: []docstore.Filter{{Field: "arrival_at", Operator: ">=", Value: *q.Ingested}}, Limit: 250}
	if err = s.startIngest(&scan, &pos, q.Cursor, uid, aad); err != nil {
		return nil, err
	}
	var out mcpDoc
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		window, e := tx.ScanChildren(nil, scan)
		if e != nil {
			return e
		}
		rows, e := visibleMCPCards(tx, window, q)
		if e != nil {
			return e
		}
		selected, pending, more := ingestWindow(rows, &pos, q.Limit)
		more = more || len(window) == scan.Limit
		cards, e := s.mcpCards(tx, uid, selected, q, budget)
		if e != nil {
			return e
		}
		out = mcpDoc{"conversations": cards, "effective_limit": q.Limit, "timezone": q.Zone}
		if len(pending) > 0 {
			out["pending_ids"] = pending
		}
		if len(cards) < len(selected) {
			more = true
			pos.advance(selected[len(cards)-1])
			out["effective_limit"] = len(cards)
		}
		if len(window) == scan.Limit && len(rows) == 0 {
			pos.advance(window[len(window)-1])
		}
		return s.finishIngest(out, pos, more, *q.Ingested, aad)
	})
	return out, err
}

func ingestAudience(uid string, q mcpoauth.ReadQuery) ([]byte, error) {
	filters := mcpDoc{"ingested_since": q.IngestedWire}
	if !q.Hidden {
		filters["shown_only"] = true
	}
	if q.Kind != "" {
		filters["kind"] = q.Kind
	}
	return mcpoauth.CursorJSON(mcpDoc{"owner": uid, "view": filters})
}

func (pos *ingestPosition) advance(row docstore.ScanRow) {
	pos.ID = row.Path[strings.LastIndexByte(row.Path, '/')+1:]
	pos.Stamp = mcpValue[time.Time](row.Fields["arrival_at"])
}

func ingestWindow(rows []docstore.ScanRow, pos *ingestPosition, limit int) ([]docstore.ScanRow, []string, bool) {
	selected := []docstore.ScanRow{}
	pending := []string{}
	for _, row := range rows {
		arrival := mcpValue[time.Time](row.Fields["arrival_at"])
		switch row.Fields["status"] {
		case "completed":
			if len(selected) == limit {
				return selected, pending, true
			}
			selected = append(selected, row)
		case "in_progress", "processing", "merging":
			if pos.active(arrival, row.UpdateTime) {
				if pos.Pin == nil || arrival.Before(*pos.Pin) {
					pos.Pin = &arrival
				}
			} else {
				if len(pending) == 20 {
					return selected, pending, true
				}
				pending = append(pending, row.Path[strings.LastIndexByte(row.Path, '/')+1:])
			}
		}
		pos.advance(row)
	}
	return selected, pending, false
}

func (s *Store) finishIngest(out mcpDoc, pos ingestPosition, more bool, since time.Time, aad []byte) error {
	out["has_more"] = more
	if more {
		fields := mcpDoc{"v": pos.V, "query_started": pos.Started}
		if pos.ID != "" {
			fields["ts"], fields["id"] = pos.Stamp, pos.ID
		}
		if pos.Pin != nil {
			fields["pin"] = pos.Pin
		}
		raw, err := json.Marshal(fields)
		if err != nil {
			return err
		}
		token, err := s.codec.MCPCursor("", raw, aad)
		if err != nil {
			return err
		}
		out["next_cursor"] = string(token)
		return nil
	}
	stamp := pos.Started.Add(-time.Minute)
	if pos.Pin != nil && pos.Pin.Before(stamp) {
		stamp = *pos.Pin
	}
	if since.After(stamp) {
		stamp = since
	}
	out["next_ingested_since"] = stamp.UTC()
	return nil
}

func (pos *ingestPosition) active(arrival, updated time.Time) bool {
	active := pos.Started.Add(-30 * time.Minute)
	return (!arrival.Before(active) || !updated.Before(active)) && !arrival.Before(pos.Started.Add(-24*time.Hour))
}

func (pos *ingestPosition) valid() bool {
	return pos.V == 1 && ((pos.ID == "" && pos.Stamp.IsZero()) || mcpoauth.ValidID(pos.ID) && !pos.Stamp.IsZero()) && !pos.Started.IsZero()
}

func (s *Store) startIngest(scan *docstore.GroupScan, pos *ingestPosition, token, uid string, aad []byte) error {
	if token != "" {
		raw, e := s.codec.MCPCursor(token, nil, aad)
		if e != nil || json.Unmarshal(raw, pos) != nil || !pos.valid() {
			return mcpoauth.ReadError(400, "Invalid ingest cursor.")
		}
		if pos.ID != "" {
			scan.After, scan.AfterPath = []any{pos.Stamp}, "users/"+uid+"/conversations/"+pos.ID
		}
	}
	return nil
}
