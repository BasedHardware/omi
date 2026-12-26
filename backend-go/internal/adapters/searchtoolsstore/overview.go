// Package searchtoolsstore counts global search tiles without initializing folders.
package searchtoolsstore

import (
	"context"
	"fmt"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type fields = map[string]any

// Store delegates starred and folder visibility to the conversation count adapter.
type Store struct {
	Budget time.Duration
	Docs   *docstore.Store
	Clock  clock.Clock
	Count  func(context.Context, apix.Call, conversations.Filter) (int, error)
}

func eq(field string, v any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: v}
}

func text(v any, fallback string) string {
	switch v {
	case nil, false, "", int64(0), float64(0):
		return fallback
	case true:
		return "True"
	default:
		return fmt.Sprint(v)
	}
}

func folder(row docstore.ScanRow) fields {
	f := row.Fields
	name := text(f["name"], "")
	if name == "" {
		return nil
	}
	icon := "📁"
	if raw, ok := f["icon"]; ok {
		icon = text(raw, "folder")
	}
	return fields{"id": path.Base(row.Path), "name": name, "color": text(f["color"], "#6B7280"), "icon": icon}
}

func (s Store) folders(ctx context.Context, c apix.Call) []fields {
	out := []fields{}
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		out = out[:0]
		q := docstore.Stream{Collection: "folders", Fields: []string{"order", "name", "icon", "color"}, Orders: []docstore.ScanOrder{{Field: "order"}}}
		return tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			if f := folder(row); f != nil {
				out = append(out, f)
			}
			return false, nil
		})
	})
	if err != nil {
		return []fields{}
	}
	return out
}

func recaps(tx docstore.TenantReadTx) (int64, error) {
	total, err := tx.CountChildren("daily_summaries")
	if err != nil || total == 0 {
		return total, err
	}
	hidden := map[string]bool{}
	for _, key := range []string{"pre_pairing_quarantined", "hidden"} {
		q := docstore.Stream{Collection: "daily_summaries", Fields: []string{"__name__"}, Filters: []docstore.Filter{eq(key, true)}}
		if err := tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) { hidden[row.Path] = true; return false, nil }); err != nil {
			return 0, err
		}
	}
	return max(0, total-int64(len(hidden))), nil
}

func memories(tx docstore.TenantReadTx) (int64, error) {
	active, err := tx.CountChildren("memory_items", eq("status", "active"))
	if err != nil || active != 0 {
		return active, err
	}
	return tx.CountChildren("memories")
}

func excluding(collection, key string, filters ...docstore.Filter) func(docstore.TenantReadTx) (int64, error) {
	return func(tx docstore.TenantReadTx) (int64, error) {
		total, err := tx.CountChildren(collection, filters...)
		if err != nil {
			return 0, err
		}
		removed, err := tx.CountChildren(collection, append(filters, eq(key, true))...)
		return max(0, total-removed), err
	}
}

func (s Store) tile(ctx context.Context, c apix.Call, fn func(docstore.TenantReadTx) (int64, error)) any {
	var value int64
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		n, e := fn(tx)
		value = n
		return e
	})
	if err != nil {
		return nil
	}
	return value
}

func (s Store) visible(ctx context.Context, c apix.Call, f conversations.Filter) any {
	f.Now = s.Clock.Now()
	n, err := s.Count(ctx, c, f)
	if err != nil {
		return nil
	}
	return n
}

// Overview gives each tile a separate read so a failed aggregation leaves just its count null.
func (s Store) Overview(ctx context.Context, c apix.Call) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(ctx, s.Budget)
	defer cancel()
	folders := s.folders(ctx, c)
	out := fields{
		"folders":  folders,
		"starred":  s.visible(ctx, c, conversations.Filter{Starred: new(true)}),
		"recaps":   s.tile(ctx, c, recaps),
		"memories": s.tile(ctx, c, memories),
		"people":   s.tile(ctx, c, excluding("people", "is_dismissed")),
		"places":   s.tile(ctx, c, excluding("conversations", "recording", docstore.Filter{Field: "geolocation.latitude", Operator: "!=", Value: nil})),
	}
	for _, f := range folders {
		f["count"] = s.visible(ctx, c, conversations.Filter{FolderSet: true, Folder: text(f["id"], "")})
	}
	return out, c.Err()
}
