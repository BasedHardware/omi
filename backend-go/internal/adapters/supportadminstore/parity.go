package supportadminstore

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// ParityPorts binds the isolated emulator's single plane. The shared apid wiring
// still needs an authoritative directory and the remaining owner ports.
func ParityPorts(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, nextID func() string) (supportadmin.Ports, error) {
	ports, err := stagingPorts(docs, redis, clk, func(time.Time) (string, error) { return nextID(), nil })
	if err != nil || docs == nil {
		return ports, err
	}
	local := parityDocuments{docs}
	store, err := New(docs, local)
	if err != nil {
		return supportadmin.Ports{}, err
	}
	ports.Targets, ports.FairUse, ports.Feedback, ports.Chunks = store, store, store, store
	ports.Expiry = local
	return ports, nil
}

type parityDocuments struct{ docs *docstore.Store }

type parityOwner struct {
	uid   supportadmin.TargetUID
	check func() error
}

func (o parityOwner) Err() error     { return o.check() }
func (o parityOwner) Tenant() string { return o.uid.String() }

func (p parityDocuments) Resolve(_ context.Context, call apix.Call, _ supportadmin.TargetUID) (DirectoryPlane, error) {
	return DirectoryPlane{Docs: p.docs, Owners: p}, call.Err()
}

func (p parityDocuments) Exists(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	return p.docs.ReadTenantRoot(ctx, parityOwner{uid, ctx.Err}, []string{"__name__"}, new(map[string]any))
}

func (p parityDocuments) ReadChild(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, collection, id string, fields []string) (supportadmin.FairState, error) {
	path := "users/" + uid.String() + "/" + collection + "/" + id
	rows, err := p.ScanChildren(ctx, call, uid, docstore.GroupScan{Collection: collection, Fields: fields, StartPath: path, Limit: 1})
	if err != nil || len(rows) == 0 || rows[0].Path != path {
		return supportadmin.FairState{}, err
	}
	return supportadmin.FairState{Fields: rows[0].Fields, Version: rows[0].UpdateTime}, nil
}

func (p parityDocuments) ScanChildren(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	parent, err := docstore.Doc("users", uid.String())
	if err != nil {
		return nil, err
	}
	var rows []docstore.ScanRow
	err = p.docs.FencedRead(ctx, parityOwner{uid, ctx.Err}, uid.String(), func(tx *docstore.Tx) error {
		var readErr error
		rows, readErr = tx.ScanChildren(parent, scan)
		return readErr
	})
	return rows, err
}

func (p parityDocuments) Normalize(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, before supportadmin.FairState, patch map[string]any) (supportadmin.FairState, bool, error) {
	if err := call.Err(); err != nil {
		return supportadmin.FairState{}, false, err
	}
	owner, err := docstore.Doc("users", uid.String())
	if err != nil {
		return supportadmin.FairState{}, false, err
	}
	ref, err := docstore.Doc("users", uid.String(), fairState, "current")
	if err != nil {
		return supportadmin.FairState{}, false, err
	}
	var current supportadmin.FairState
	var changed bool
	err = p.docs.Fenced(ctx, parityOwner{uid, ctx.Err}, uid.String(), func(tx *docstore.Tx) error {
		current, changed = before, false
		exists, readErr := tx.Get(owner, new(struct{}))
		if readErr != nil || !exists {
			return readErr
		}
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
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return before, false, nil
	}
	return current, changed && err == nil, err
}
