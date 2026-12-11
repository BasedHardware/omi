package taskintegrationsstore

import (
	"context"
	"maps"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

const (
	contextSnapshots = "task_context_snapshots"
	loopSnapshots    = "task_open_loop_snapshots"
)

// SnapshotRequest holds a validated body with its device binding applied, or a binding
// error to report after checking generation.
type SnapshotRequest struct {
	Mutation
	Kind         taskintegrations.Contract
	BindingError error
}

type snapshotKey struct {
	collection, storageID, publicID, receiptID string
}

// Snapshot replaces one device's bounded state and records the response atomically.
func (s *Store) Snapshot(ctx context.Context, call apix.Call, input SnapshotRequest) (taskintegrations.Document, error) {
	record, err := fenced(ctx, call, s.docs, false, func(o ownerTx) (taskintegrations.Document, error) {
		if err := o.requireGeneration(input.Generation); err != nil {
			return nil, err
		}
		if input.BindingError != nil {
			return nil, input.BindingError
		}
		if err := s.validateSnapshot(o, input); err != nil {
			return nil, err
		}
		return o.writeSnapshot(input, snapshotIdentity(input))
	})
	if err != nil {
		return nil, err
	}
	cutoff := taskintegrations.Time(input.Body, "generated_at")
	if err := s.cleanupReceipts(ctx, call, cutoff); err != nil && s.log != nil {
		s.log.WarnContext(ctx, "task snapshot receipt cleanup did not complete")
	}
	return record, nil
}

func (s *Store) validateSnapshot(o ownerTx, input SnapshotRequest) error {
	generated, expires := taskintegrations.Time(input.Body, "generated_at"), taskintegrations.Time(input.Body, "expires_at")
	loop := input.Kind == taskintegrations.OpenLoopSnapshot
	if loop && input.Body["owner"] != o.uid {
		return ErrInvalidWindow
	}
	if !generated.Before(expires) || !expires.After(input.Now) || expires.Sub(generated) > time.Hour ||
		generated.After(input.Now.Add(5*time.Minute)) {
		return ErrInvalidWindow
	}
	if !loop {
		return nil
	}
	if s.subjects == nil {
		return ErrPeerUnavailable
	}
	id := taskintegrations.String(input.Body, "workstream_id")
	allowed, err := s.subjects.OpenWorkstream(o.tx, o.uid, id, input.Generation)
	if err == nil && !allowed {
		return ErrInvalidWindow
	}
	return err
}

func snapshotIdentity(input SnapshotRequest) snapshotKey {
	generation := genText(input.Generation)
	device := taskintegrations.String(input.Body, "device_id")
	key := snapshotKey{collection: contextSnapshots, storageID: taskintegrations.StableID("context", generation, device),
		publicID: taskintegrations.String(input.Body, "snapshot_id")}
	if input.Kind == taskintegrations.OpenLoopSnapshot {
		id := taskintegrations.StableID("loop-snapshot", generation, device,
			taskintegrations.String(input.Body, "runtime_id"), taskintegrations.String(input.Body, "workstream_id"))
		key.collection, key.storageID, key.publicID = loopSnapshots, id, id
	}
	key.receiptID = taskintegrations.StableID("snapshot-receipt", generation, string(input.Kind), input.Key)
	return key
}

func (o ownerTx) writeSnapshot(input SnapshotRequest, key snapshotKey) (taskintegrations.Document, error) {
	receiptRef, err := o.doc(receipts, key.receiptID)
	if err != nil {
		return nil, err
	}
	prior, err := get(o.tx, receiptRef)
	if err != nil {
		return nil, err
	}
	hash := taskintegrations.RequestHash(input.Body)
	if prior != nil {
		if prior["request_hash"] != hash {
			return nil, ErrConflict
		}
		record, issues := taskintegrations.Validate(taskintegrations.SnapshotReceipt, prior["receipt"])
		if len(issues) != 0 {
			return nil, ErrMalformed
		}
		return record, nil
	}
	ref, err := o.doc(key.collection, key.storageID)
	if err != nil {
		return nil, err
	}
	current, err := get(o.tx, ref)
	if err != nil {
		return nil, err
	}
	if err := compareSnapshot(input, current); err != nil {
		return nil, err
	}
	payload := maps.Clone(input.Body)
	payload["account_generation"], payload["_receipt_id"] = input.Generation, key.receiptID
	if err := o.tx.Set(ref, payload); err != nil {
		return nil, err
	}
	expires := taskintegrations.Time(input.Body, "expires_at")
	record := taskintegrations.Document{"snapshot_id": key.publicID, "replaced": current != nil, "expires_at": expires}
	return record, o.tx.Set(receiptRef, taskintegrations.Document{
		"account_generation": input.Generation, "request_hash": hash, "receipt": record, "expires_at": expires,
	})
}

func compareSnapshot(input SnapshotRequest, current taskintegrations.Document) error {
	if current == nil {
		return nil
	}
	stored, err := storedModel(input.Kind, current)
	if err != nil {
		return err
	}
	next, previous := taskintegrations.Time(input.Body, "generated_at"), taskintegrations.Time(stored, "generated_at")
	if next.Before(previous) {
		return ErrStale
	}
	if next.Equal(previous) && !taskintegrations.SameSnapshot(input.Body, stored) {
		return ErrConflict
	}
	return nil
}

func (s *Store) cleanupReceipts(ctx context.Context, call apix.Call, cutoff time.Time) error {
	uid := call.Tenant()
	return s.docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		parent, err := docstore.Doc("users", uid)
		if err != nil {
			return err
		}
		rows, err := tx.ScanChildren(parent, docstore.GroupScan{
			Collection: receipts, Limit: 50, Fields: []string{"expires_at"},
			Filters: []docstore.Filter{{Field: "expires_at", Operator: "<=", Value: cutoff}},
			Orders:  []docstore.ScanOrder{{Field: "expires_at"}},
		})
		if err != nil {
			return err
		}
		for _, row := range rows {
			ref, err := docstore.Doc("users", uid, receipts, path.Base(row.Path))
			if err != nil {
				return err
			}
			if err := tx.Delete(ref); err != nil {
				return err
			}
		}
		return nil
	})
}
