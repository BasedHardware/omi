// Package integration is an executable example of dark composition.
// Only this test root imports the unit, its store and the platform together.
package integration

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	store "github.com/BasedHardware/omi/backend-go/internal/store/chatwritestore"
)

type fields = map[string]any
type repository struct {
	db    *docstore.Store
	redis *redisx.Client
}

func (r repository) Status(ctx context.Context, uid string) (apix.Marker, error) {
	data, err := r.db.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: data != nil, Status: data["wipe_status"]}, err
}

func (r repository) fence(ctx context.Context, c apix.Call) store.Fence {
	return func(fn func(store.Tx) error) error {
		return r.db.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return fn(owner(tx, c.Tenant())) })
	}
}

func owner(tx *docstore.Tx, uid string) store.RatingTx {
	return store.Owner(uid, tx, docstore.Doc, func(root docstore.Ref, col string, equal fields, newest bool, limit int) ([]store.Row, error) {
		q := docstore.GroupScan{Collection: col, FullDocument: true, Limit: limit, DocumentIDDescending: newest}
		for field, value := range equal {
			q.Filters = append(q.Filters, docstore.Filter{Field: field, Operator: "==", Value: value})
		}
		if newest {
			q.Orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		}
		rows, err := tx.ScanChildren(root, q)
		if err != nil {
			return nil, err
		}
		out := make([]store.Row, len(rows))
		for i, row := range rows {
			out[i] = store.Row{ID: store.DocumentID(row.Path), Data: row.Fields}
		}
		return out, nil
	})
}

func (r repository) Session(ctx context.Context, c apix.Call, id string, patch fields, create bool, now time.Time) (fields, bool, error) {
	return store.Session(r.fence(ctx, c), id, patch, create, now)
}

func (r repository) Target(ctx context.Context, c apix.Call, id string, app any) (string, any, bool, error) {
	return store.Target(r.fence(ctx, c), id, app)
}

func (r repository) Delete(ctx context.Context, c apix.Call, id string, app any, cascade bool) (int, error) {
	return store.Delete(r.fence(ctx, c), id, app, cascade)
}

func (r repository) Attachments(ctx context.Context, c apix.Call, id string) ([]fields, error) {
	return store.Attachments(r.fence(ctx, c), id)
}

func (r repository) Cleanup(ctx context.Context, c apix.Call, id string, files []fields, drop bool) error {
	return store.Cleanup(r.fence(ctx, c), id, files, drop)
}

func (r repository) SaveFiles(ctx context.Context, c apix.Call, files []fields) ([]fields, error) {
	return store.SaveFiles(r.fence(ctx, c), files)
}

func (r repository) Initial(ctx context.Context, c apix.Call, id, fallback string, msg fields) (fields, bool, error) {
	return store.Initial(r.fence(ctx, c), id, fallback, msg)
}

func (r repository) Saved(ctx context.Context, c apix.Call, id string) (fields, bool, error) {
	return store.Saved(r.fence(ctx, c), id)
}

func (r repository) Missing(ctx context.Context, c apix.Call, ids []string) (int, error) {
	return store.Missing(r.fence(ctx, c), ids)
}

func (r repository) Report(ctx context.Context, c apix.Call, id string) (string, error) {
	return store.Report(r.fence(ctx, c), id)
}

func (r repository) Rate(ctx context.Context, c apix.Call, id string, input fields) (string, error) {
	var run string
	err := r.db.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var rateErr error
		run, rateErr = store.Rate(owner(tx, c.Tenant()), c.Tenant(), id, input)
		return rateErr
	})
	return run, err
}

func (r repository) Share(ctx context.Context, c apix.Call, ids []string) (string, error) {
	if err := c.Err(); err != nil {
		return "", err
	}
	return store.Share(c.Tenant(), "Ava", ids, func(k, v string, d time.Duration) error { return r.redis.SetEX(ctx, k, v, d) })
}

func (r repository) Submit(ctx context.Context, c apix.Call, id, result string) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	return store.Submit(c.Tenant(), id, result, func(args ...string) (int64, error) { v, err := r.redis.Do(ctx, args...); return v.Int, err })
}
