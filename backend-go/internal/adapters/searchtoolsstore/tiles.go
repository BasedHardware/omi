package searchtoolsstore

import (
	"context"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Tiles shares one visibility scan between starred and all folder counts.
type Tiles struct {
	Budget time.Duration
	Docs   *docstore.Store
	Clock  clock.Clock
}

func text(v any, fallback string) string {
	if !pyvalue.Truthy(v) {
		return fallback
	}
	if t, ok := v.(time.Time); ok {
		format := "2006-01-02 15:04:05"
		if t.Nanosecond() != 0 {
			format += ".000000"
		}
		return t.UTC().Format(format + "-07:00")
	}
	return memories.PythonText(v)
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

func tileFolders(tx docstore.TenantReadTx) []fields {
	out := []fields{}

	q := docstore.Stream{Collection: "folders", Fields: []string{"order", "name", "icon", "color"}, Orders: []docstore.ScanOrder{{Field: "order"}}}
	err := tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
		if f := folder(row); f != nil {
			out = append(out, f)
		}
		return false, nil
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

func memoryCount(tx docstore.TenantReadTx) (int64, error) {
	active, err := tx.CountChildren("memory_items", eq("status", "active"))
	if err != nil || active != 0 {
		return active, err
	}
	return tx.CountChildren("memories")
}

func excluding(tx docstore.TenantReadTx, collection, key string, filters ...docstore.Filter) (int64, error) {
	total, err := tx.CountChildren(collection, filters...)
	if err != nil {
		return 0, err
	}
	removed, err := tx.CountChildren(collection, append(filters, eq(key, true))...)
	return max(0, total-removed), err
}

func tile(n int64, err error) any {
	if err != nil {
		return nil
	}
	return n
}

// Overview reads the folders without initializing them. A failed count
// leaves its tile null, including a filtered scan over the row budget.
func (s Tiles) Overview(ctx context.Context, c apix.Call) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(ctx, s.Budget)
	defer cancel()
	out := fields{"folders": []fields{}, "starred": nil, "recaps": nil, "memories": nil, "people": nil, "places": nil}
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		list := tileFolders(tx)
		out["folders"] = list
		hidden, places := visibility(tx, float64(s.Clock.Now().UnixMicro())/1e6)
		out["places"] = places
		out["starred"] = hidden.count(tx, "")
		for _, f := range list {
			f["count"] = hidden.count(tx, text(f["id"], ""))
		}
		out["recaps"] = tile(recaps(tx))
		out["memories"] = tile(memoryCount(tx))
		out["people"] = tile(excluding(tx, "people", "is_dismissed"))
		return nil
	})
	if err != nil && ctx.Err() == nil {
		return nil, err
	}
	return out, c.Err()
}
