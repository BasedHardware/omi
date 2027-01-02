package accountdeletionstore

import (
	"context"
	"errors"
	"slices"
	"strings"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Blobs supplies only images belonging to the authenticated owner.
type Blobs interface {
	Pixels(context.Context, apix.Call, string) ([]byte, error)
}

// Exporter composes a fenced document snapshot with retained images.
type Exporter struct {
	Store
	Images        Blobs
	ObserveDamage func()
}

// DisplayAudio expands packed spans only for conversations included in the export.
func (e Exporter) DisplayAudio(row api.Record) api.Record {
	return audiospans.ForDisplay(row, e.ObserveDamage)
}

// Snapshot reads only allowlisted sections, including dismissed people.
func (e Exporter) Snapshot(ctx context.Context, c apix.Call) (api.Snapshot, error) {
	uid := c.Tenant()
	var out api.Snapshot
	err := e.DB.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		out = api.Snapshot{Rows: map[string][]api.Record{}}
		ref, err := docstore.Doc("users", uid)
		if err != nil {
			return err
		}
		if _, err = tx.Get(ref, &out.Profile); err != nil {
			return err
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
		dropEarly(out.Rows)
		return nil
	})
	if err != nil {
		return api.Snapshot{}, err
	}
	return out, nil
}

// dropEarly leaves out what services/users/data_export.py leaves out: marked and hidden rows, and
// every row of a conversation that is marked, hidden, deleted or withdrawn.
func dropEarly(sections map[string][]api.Record) {
	gone := map[any]bool{}
	for _, row := range sections["conversations"] {
		if playback.Withheld(row) || row["deleted"] == true || playback.Withdrawn(row) {
			gone[row["id"]] = true
		}
	}
	for key, rows := range sections {
		sections[key] = slices.DeleteFunc(rows, func(row api.Record) bool {
			return playback.Withheld(row) || key == "conversations" && ofGone(gone, row["id"]) || ofGone(gone, row["conversation_id"]) || ofGone(gone, row["parent_id"])
		})
	}
}

func ofGone(gone map[any]bool, id any) bool {
	name, ok := id.(string)
	return ok && gone[name]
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
