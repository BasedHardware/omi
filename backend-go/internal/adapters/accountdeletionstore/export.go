package accountdeletionstore

import (
	"context"
	"errors"
	"strings"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Blobs supplies only images belonging to the authenticated owner.
type Blobs interface {
	Pixels(context.Context, apix.Call, string) ([]byte, error)
}

// Exporter composes a fenced document snapshot with the Redis mirror and blobs.
type Exporter struct {
	Store
	Images Blobs
}

// Snapshot reads only allowlisted sections, including dismissed people.
func (e Exporter) Snapshot(ctx context.Context, c apix.Call) (api.Snapshot, error) {
	uid := c.Tenant()
	var out api.Snapshot
	err := e.DB.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		out = api.Snapshot{Rows: map[string][]api.Record{}}
		for name, dst := range map[string]*api.Record{"users": &out.Profile, "plugin_user_state": &out.Plugins} {
			ref, err := docstore.Doc(name, uid)
			if err != nil {
				return err
			}
			if _, err = tx.Get(ref, dst); err != nil {
				return err
			}
		}
		for _, t := range api.Inventory() {
			if t.Key == "" {
				continue
			}
			rows, err := portableRows(tx, uid, t.Name)
			if err != nil {
				return err
			}
			out.Rows[t.Key] = rows
		}
		return nil
	})
	if err != nil {
		return api.Snapshot{}, err
	}
	if e.Mirror == nil {
		return api.Snapshot{}, errors.New("missing plugin mirror")
	}
	legacy, err := e.Mirror.Plugins(ctx, uid)
	if err != nil {
		return api.Snapshot{}, err
	}
	out.Plugins, err = redact(out.Plugins, legacy)
	if err != nil {
		return api.Snapshot{}, err
	}
	return out, nil
}

func redact(stored, legacy api.Record) (api.Record, error) {
	const hidden = "[redacted credential]"
	out := api.Record{}
	for _, key := range append(scalars(), "zapier_subscribes") {
		val := stored[key]
		if val == nil {
			val = legacy[key]
		}
		if val == nil {
			continue
		}
		switch key {
		case "notion_crm_api_key":
			out[key] = hidden
		case "zapier_subscribes":
			var count int
			switch hooks := val.(type) {
			case []any:
				count = len(hooks)
			case []string:
				count = len(hooks)
			default:
				return nil, errors.New("invalid hook list")
			}
			if count > 0 {
				masks := make([]string, count)
				for i := range masks {
					masks[i] = hidden
				}
				out[key] = masks
			}
		default:
			out[key] = val
		}
	}
	return out, nil
}

func portableRows(tx *docstore.Tx, uid, path string) ([]api.Record, error) {
	collection, child, nested := strings.Cut(path, "/*/")
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	if !nested {
		return scan(tx, root, collection, "")
	}
	ids, err := tx.PortabilityParents(collection)
	if err != nil {
		return nil, err
	}
	var all []api.Record
	for _, id := range ids {
		parent, err := docstore.Doc("users", uid, collection, id)
		if err != nil {
			return nil, err
		}
		rows, err := scan(tx, parent, child, id)
		if err != nil {
			return nil, err
		}
		all = append(all, rows...)
	}
	return all, nil
}

func scan(tx *docstore.Tx, parent docstore.Ref, name, id string) ([]api.Record, error) {
	query := docstore.GroupScan{Collection: name, Limit: 200, FullDocument: true}
	var out []api.Record
	for {
		page, err := tx.ScanChildren(parent, query)
		if err != nil {
			return nil, err
		}
		for _, row := range page {
			if _, ok := row.Fields["id"]; !ok {
				row.Fields["id"] = row.Path[strings.LastIndex(row.Path, "/")+1:]
			}
			if id != "" {
				row.Fields["parent_id"] = id
			}
			out = append(out, row.Fields)
			query.AfterPath = row.Path
		}
		if len(page) < query.Limit {
			return out, nil
		}
	}
}

// Pixels refuses to omit retained images when the blob reader is unavailable.
func (e Exporter) Pixels(ctx context.Context, c apix.Call, id string) ([]byte, error) {
	if e.Images == nil {
		return nil, errors.New("missing portable image reader")
	}
	if err := c.Err(); err != nil {
		return nil, err
	}
	return e.Images.Pixels(ctx, c, id)
}
