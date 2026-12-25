package searchtoolsstore

import (
	"cmp"
	"context"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type fields = map[string]any

func str(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func eq(field string, v any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: v}
}

type counter func(string, ...docstore.Filter) *int64

func visible(count counter, match docstore.Filter) *int64 {
	const coll = "conversations"
	active := eq("discarded", false)
	deleted, recording := eq("deleted", true), eq("recording", true)
	n := count(coll, active, match)
	d := count(coll, active, match, deleted)
	r := count(coll, active, match, recording)
	both := count(coll, active, match, deleted, recording)
	if n == nil || d == nil || r == nil || both == nil {
		return nil
	}
	value := max(0, *n-*d-*r+*both)
	return &value
}

func places(count counter) *int64 {
	geo := docstore.Filter{Field: "geolocation.latitude", Operator: "!=", Value: nil}
	n := count("conversations", geo)
	deleted, recording := eq("deleted", true), eq("recording", true)
	d := count("conversations", geo, deleted)
	r := count("conversations", geo, recording)
	both := count("conversations", geo, deleted, recording)
	if n == nil || d == nil || r == nil || both == nil {
		return nil
	}
	v := max(0, *n-*d-*r+*both)
	return &v
}

func folders(tx *docstore.Tx, parent docstore.Ref, count counter) []fields {
	scan := docstore.GroupScan{Collection: "folders", Orders: []docstore.ScanOrder{{Field: "order"}}, Fields: []string{"name", "color", "icon", "order"}, Limit: 200}
	out := []fields{}
	for {
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return []fields{}
		}
		for _, row := range rows {
			f := row.Fields
			if str(f["name"]) == "" {
				continue
			}
			id := path.Base(row.Path)
			out = append(out, fields{"id": id, "name": f["name"], "color": cmp.Or(str(f["color"]), "#6B7280"), "icon": cmp.Or(str(f["icon"]), "folder"), "count": visible(count, eq("folder_id", id))})
		}
		if len(rows) < scan.Limit {
			return out
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return []fields{}
		}
	}
}

// Overview counts tiles independently in a deletion-fenced snapshot.
func (s Store) Overview(ctx context.Context, c apix.Call) (map[string]any, error) {
	parent, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return nil, err
	}
	var out fields
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		count := func(coll string, filters ...docstore.Filter) *int64 {
			n, e := tx.CountChildren(ctx, parent, coll, filters...)
			if e != nil {
				return nil
			}
			return &n
		}
		memories := count("memory_items", eq("status", "active"))
		if memories != nil && *memories == 0 {
			memories = count("memories")
		}
		out = fields{"starred": visible(count, eq("starred", true)), "recaps": count("daily_summaries"), "memories": memories, "people": count("people"), "places": places(count), "folders": folders(tx, parent, count)}
		return nil
	})
	return out, err
}
