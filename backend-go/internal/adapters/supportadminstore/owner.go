package supportadminstore

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type ownerDocuments struct{ docs *docstore.Store }

type ownerCall struct {
	uid   supportadmin.TargetUID
	check func() error
}

func (o ownerCall) Err() error     { return o.check() }
func (o ownerCall) Tenant() string { return o.uid.String() }

func (p ownerDocuments) Resolve(_ context.Context, call apix.Call, _ supportadmin.TargetUID) (DirectoryPlane, error) {
	return DirectoryPlane{Docs: p.docs, Owners: p}, call.Err()
}

func (p ownerDocuments) Exists(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	return p.docs.ReadTenantRoot(ctx, ownerCall{uid, ctx.Err}, []string{"__name__"}, new(map[string]any))
}

func (p ownerDocuments) ReadChild(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, collection, id string, fields []string) (supportadmin.FairState, error) {
	path := "users/" + uid.String() + "/" + collection + "/" + id
	rows, err := p.ScanChildren(ctx, call, uid, docstore.GroupScan{Collection: collection, Fields: fields, StartPath: path, Limit: 1})
	if err != nil || len(rows) == 0 || rows[0].Path != path {
		return supportadmin.FairState{}, err
	}
	return supportadmin.FairState{Fields: rows[0].Fields, Version: rows[0].UpdateTime}, nil
}

func (p ownerDocuments) ScanChildren(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	var rows []docstore.ScanRow
	err := p.docs.ReadTenant(ctx, ownerCall{uid, ctx.Err}, func(tx docstore.TenantReadTx) error {
		var readErr error
		rows, readErr = tx.ScanChildren(nil, scan)
		return readErr
	})
	return rows, err
}

func (p ownerDocuments) Normalize(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, before supportadmin.FairState, patch map[string]any) (supportadmin.FairState, bool, error) {
	if err := call.Err(); err != nil {
		return supportadmin.FairState{}, false, err
	}
	if call.Principal().Class != apix.AuthNone && call.Tenant() != uid.String() {
		return supportadmin.FairState{}, false, docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", uid.String(), fairState, "current")
	if err != nil {
		return supportadmin.FairState{}, false, err
	}
	var current supportadmin.FairState
	var changed bool
	err = p.docs.Fenced(ctx, ownerCall{uid, ctx.Err}, uid.String(), func(tx *docstore.Tx) error {
		changed = false
		// Restriction expiry uses the merge path. Only warning and throttle compare before decay.
		if before.Fields["stage"] == "restrict" {
			if mergeErr := tx.Merge(ref, patch); mergeErr != nil {
				return mergeErr
			}
			current = before
			current.Fields = maps.Clone(before.Fields)
			maps.Copy(current.Fields, patch)
			changed = true
			return nil
		}
		var readErr error
		current = supportadmin.FairState{}
		current.Version, readErr = tx.GetVersion(ref, &current.Fields)
		if readErr != nil || current.Version.IsZero() || !current.Version.Equal(before.Version) {
			return readErr
		}
		if writeErr := tx.Update(ref, patch); writeErr != nil {
			return writeErr
		}
		maps.Copy(current.Fields, patch)
		changed = true
		return nil
	})

	return current, changed && err == nil, err
}

// FairUsePorts serves one authoritative Firestore database.
func FairUsePorts(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, enabled bool, bucket int64) (supportadmin.Ports, error) {
	local := ownerDocuments{docs}
	var store *Store
	var meter *Meter
	if docs != nil {
		var err error
		store, err = New(docs, local)
		if err != nil {
			return supportadmin.Ports{}, err
		}
		meter, err = NewMeter(redis, clk, enabled, bucket)
		if err != nil {
			return supportadmin.Ports{}, err
		}
	}
	return supportadmin.Ports{Clock: clk, Targets: store, FairUse: store, Expiry: local, Meter: meter}, nil
}
