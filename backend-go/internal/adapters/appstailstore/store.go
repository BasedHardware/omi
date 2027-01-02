// Package appstailstore persists the dark apps tail on Firestore and Redis.
package appstailstore

import (
	"bytes"
	"context"
	"encoding/json"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type data = map[string]any

const apps = "plugins_data"

// Store has no process cache. Prefix isolates Redis fixtures, empty in production.
type Store struct {
	Docs   *docstore.Store
	Redis  *redisx.Client
	Prefix string
}

var _ appstail.Store = Store{}

func str(d data, key string) string {
	s, ok := d[key].(string)
	if !ok {
		return ""
	}
	return s
}

// App returns a fresh snapshot for a subsequent compare-and-write.
func (s Store) App(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	ref, err := docstore.Doc(apps, id)
	if err != nil {
		return nil, err
	}
	var d data
	_, err = s.Docs.ReadGlobal(ctx, ref, &d)
	return d, err
}

// TenantDoc reads the user or conversation in the deletion-marker snapshot. A conversation hidden
// as an early recording, or withdrawn by its owner, reads as absent.
func (s Store) TenantDoc(ctx context.Context, c apix.Call, path ...string) (map[string]any, error) {
	var d data
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		d = nil
		_, e := tx.Get(path, &d)
		if playback.Quarantined(d) || playback.Withdrawn(d) {
			d = nil
		}
		return e
	})
	return d, err
}

func matches(d, filters data) bool {
	if d == nil {
		return false
	}
	for k, v := range filters {
		switch k {
		case "capabilities":
			caps, ok := d[k].([]any)
			if !ok {
				return false
			}
			if !slices.Contains(caps, v) {
				return false
			}
		case "twitter.username":
			tw, ok := d["twitter"].(data)
			if !ok {
				return false
			}
			if tw["username"] != v {
				return false
			}
		default:
			if d[k] != v {
				return false
			}
		}
	}
	return true
}

// Find rechecks the filter after fetching the full record, including owner
// constraints that might have changed since the indexed scan.
func (s Store) Find(ctx context.Context, c apix.Call, filters data) ([]map[string]any, error) {
	scan := docstore.GroupScan{Collection: apps, Fields: []string{"id"}, Limit: 200}
	for k, v := range filters {
		op := "=="
		if k == "capabilities" {
			op = "array-contains"
		}
		scan.Filters = append(scan.Filters, docstore.Filter{Field: k, Operator: op, Value: v})
	}
	includeID := needsID(filters)
	out := []data{}
	for {
		rows, err := s.Docs.ScanGlobal(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			id := strings.TrimPrefix(row.Path, apps+"/")
			d, e := s.App(ctx, c, id)
			if e != nil {
				return nil, e
			}
			if !matches(d, filters) {
				continue
			}
			if includeID {
				d["doc_id"] = id
			}
			out = append(out, d)
		}
		if len(rows) < scan.Limit {
			return out, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

// delegated forwards request liveness for admin targets and Redis-bound callbacks.
type delegated struct {
	owner string
	check func() error
}

func (g delegated) Tenant() string { return g.owner }
func (g delegated) Err() error     { return g.check() }

// Apply verifies the entire snapshot, including owner, publication and PKCE
// verifier. No provider operation runs inside a retryable Firestore transaction.
func (s Store) Apply(ctx context.Context, c apix.Call, ch appstail.Change) error {
	ref, err := docstore.Doc(apps, ch.ID)
	if err != nil {
		return err
	}
	if err = c.Err(); err != nil {
		return err
	}
	var live docstore.Live = c
	if c.Tenant() == "" {
		if c.Principal().Class != apix.AuthAdminKey && c.Principal().Class != apix.AuthNone {
			return docstore.ErrOwnerMismatch
		}
		live = delegated{ch.Owner, ctx.Err}
	}
	err = s.Docs.Fenced(ctx, live, live.Tenant(), func(tx *docstore.Tx) error {
		return commit(tx, ref, ch, live.Tenant())
	})
	if err != nil {
		return err
	}
	return s.invalidate(ctx, ch.ID, ch.Catalog)
}

func checkSource(tx *docstore.Tx, uid string) error {
	ref, err := docstore.Doc(docstore.MarkerCollection, uid)
	if err != nil {
		return err
	}
	var d data
	exists, err := tx.Get(ref, &d)
	if err != nil {
		return err
	}
	if docstore.Blocks(exists, d["wipe_status"]) {
		return docstore.ErrOwnerDeleting
	}
	return nil
}

// Keys projects only list-safe fields, newest first, under the owner fence.
func (s Store) Keys(ctx context.Context, c apix.Call, id string) ([]map[string]any, error) {
	ref, err := docstore.Doc(apps, id)
	if err != nil {
		return nil, err
	}
	uid := c.Tenant()
	scan := docstore.GroupScan{Collection: "api_keys", Fields: []string{"id", "label", "created_at"}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, Limit: 200}
	out := []data{}
	for {
		if err = c.Err(); err != nil {
			return nil, err
		}
		rows, e := s.Docs.ScanGlobalChildren(ctx, ref, scan)
		if e != nil {
			return nil, e
		}
		for _, row := range rows {
			row.Fields["secret"] = nil
			out = append(out, row.Fields)
		}
		if len(rows) < scan.Limit {
			break
		}
		scan, e = scan.AfterRow(rows[len(rows)-1])
		if e != nil {
			return nil, e
		}
	}
	// plugins_data is a global root. Recheck the owner under the deletion
	// fence after the projected scan, before disclosing any metadata.
	err = s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var d data
		if _, e := tx.Get(ref, &d); e != nil {
			return e
		}
		if d["uid"] != uid {
			return docstore.ErrOwnerMismatch
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return out, nil
}

// Tester serializes merge operations against the same tester document.
func (s Store) Tester(ctx context.Context, c apix.Call, op string, fields data) error {
	if err := c.Err(); err != nil {
		return err
	}
	if c.Principal().Class != apix.AuthAdminKey {
		return docstore.ErrOwnerMismatch
	}
	uid := str(fields, "uid")
	ref, err := docstore.Doc("testers", uid)
	if err != nil {
		return err
	}
	err = s.Docs.Fenced(ctx, delegated{uid, ctx.Err}, uid, func(tx *docstore.Tx) error {
		if op == "tester" {
			return tx.Set(ref, fields)
		}
		d := data{}
		if _, e := tx.Get(ref, &d); e != nil {
			return e
		}
		id := str(fields, "app_id")
		ids, ok := d["apps"].([]any)
		if !ok {
			ids = []any{}
		}
		if op == "grant" && !slices.Contains(ids, any(id)) {
			ids = append(ids, id)
		}
		if op == "revoke" {
			ids = slices.DeleteFunc(ids, func(v any) bool { return v == id })
		}
		d["apps"] = append([]any{}, ids...)
		return tx.Set(ref, d)
	})
	if err != nil {
		return err
	}
	return s.evict(ctx, []string{"is_tester:" + uid, "user_apps_slice:" + uid + ":0", "user_apps_slice:" + uid + ":1"})
}

// Available reproduces marketplace visibility, including the narrower MCP rule.
func (s Store) Available(ctx context.Context, c apix.Call, d data) (bool, error) {
	if d == nil {
		return false, nil
	}
	uid := str(d, "uid")
	if uid != "" {
		marker, err := s.Docs.ReadDeletionMarker(ctx, uid)
		if err != nil {
			return false, err
		}
		if docstore.Blocks(marker != nil, marker["wipe_status"]) {
			return false, nil
		}
	}
	if uid == c.Tenant() {
		return true, nil
	}
	ext, ok := d["external_integration"].(data)
	if !ok {
		ext = nil
	}
	if str(ext, "mcp_server_url") != "" {
		return d["approved"] == true && d["private"] == false, nil
	}
	if d["private"] != true {
		return true, nil
	}
	ref, err := docstore.Doc("testers", c.Tenant())
	if err != nil {
		return false, err
	}
	var tester data
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		tester = nil
		_, e := tx.Get(ref, &tester)
		return e
	})
	return tester != nil, err
}

func sameRecord(a, b data) bool {
	x, err := json.Marshal(a)
	if err != nil {
		return false
	}
	y, err := json.Marshal(b)
	return err == nil && bytes.Equal(x, y)
}

func commit(tx *docstore.Tx, ref docstore.Ref, ch appstail.Change, owner string) error {
	if ch.Before == nil {
		if ch.Fields["uid"] != owner {
			return docstore.ErrOwnerMismatch
		}
		return tx.Create(ref, ch.Fields)
	}
	var current data
	found, e := tx.Get(ref, &current)
	if e != nil {
		return e
	}
	if !found || current["uid"] != ch.Owner || !sameRecord(current, ch.Before) {
		return appstail.ErrChanged
	}
	if ch.Owner != owner {
		if len(ch.Fields) != 1 || ch.Fields["uid"] != owner {
			return docstore.ErrOwnerMismatch
		}
		if e = checkSource(tx, ch.Owner); e != nil {
			return e
		}
	}
	if ch.Fields == nil {
		return tx.Delete(ref)
	}
	return tx.Update(ref, ch.Fields)

}

func needsID(filters data) bool {
	return len(filters) == 1 && (filters["username"] != nil || filters["uid"] != nil)
}
