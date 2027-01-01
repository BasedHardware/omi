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

// early is the account's conversations with the pre-pairing mark; nil when they could not be read.
type early []fields

// readEarly reads them once for every tile. Two equality queries need no composite index.
func readEarly(tx *docstore.Tx, parent docstore.Ref) early {
	out, seen := early{}, map[string]bool{}
	for _, mark := range []docstore.Filter{eq("pre_pairing_quarantined", true), eq("home_hidden_reason", "pre_account_untrusted_capture")} {
		scan := docstore.GroupScan{
			Collection: "conversations", Filters: []docstore.Filter{mark}, Limit: 500,
			Fields: []string{"discarded", "deleted", "recording", "starred", "folder_id", "geolocation.latitude"},
		}
		for {
			rows, err := tx.ScanChildren(parent, scan)
			if err != nil {
				return nil
			}
			for _, row := range rows {
				if !seen[row.Path] {
					seen[row.Path] = true
					out = append(out, row.Fields)
				}
			}
			if len(rows) < scan.Limit {
				break
			}
			if scan, err = scan.AfterRow(rows[len(rows)-1]); err != nil {
				return nil
			}
		}
	}
	return out
}

// count skips recordings: the callers have subtracted those already.
func (e early) count(match func(fields) bool) int64 {
	var n int64
	for _, row := range e {
		if row["recording"] != true && match(row) {
			n++
		}
	}
	return n
}

func visible(count counter, marked early, match docstore.Filter) *int64 {
	const coll = "conversations"
	active := eq("discarded", false)
	deleted, recording := eq("deleted", true), eq("recording", true)
	n := count(coll, active, match)
	d := count(coll, active, match, deleted)
	r := count(coll, active, match, recording)
	both := count(coll, active, match, deleted, recording)
	if n == nil || d == nil || r == nil || both == nil || marked == nil {
		return nil
	}
	hidden := marked.count(func(row fields) bool {
		return row["discarded"] == false && row["deleted"] != true && row[match.Field] == match.Value
	})
	value := max(0, *n-*d-*r+*both-hidden)
	return &value
}

func places(count counter, marked early) *int64 {
	geo := docstore.Filter{Field: "geolocation.latitude", Operator: "!=", Value: nil}
	n := count("conversations", geo)
	recordings := count("conversations", geo, eq("recording", true))
	if n == nil || recordings == nil || marked == nil {
		return nil
	}
	hidden := marked.count(func(row fields) bool {
		location, ok := row["geolocation"].(fields)
		return ok && location["latitude"] != nil
	})
	v := max(0, *n-*recordings-hidden)
	return &v
}

func folders(tx *docstore.Tx, parent docstore.Ref, count counter, marked early) []fields {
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
			out = append(out, fields{"id": id, "name": f["name"], "color": cmp.Or(str(f["color"]), "#6B7280"), "icon": cmp.Or(str(f["icon"]), "folder"), "count": visible(count, marked, eq("folder_id", id))})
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
		marked := readEarly(tx, parent)
		out = fields{"starred": visible(count, marked, eq("starred", true)), "recaps": count("daily_summaries"), "memories": memories, "people": count("people"), "places": places(count, marked), "folders": folders(tx, parent, count, marked)}
		return nil
	})
	return out, err
}
