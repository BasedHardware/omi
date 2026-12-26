package userstailstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func delayedSlot(uid string, row doc) time.Time {
	started := field[time.Time](row, "post_window_started_at")
	if row["post_window"] != true || started.IsZero() {
		return time.Time{}
	}
	digest := sha256.Sum256([]byte(uid))
	offset := int64(binary.BigEndian.Uint32(digest[:4])) % 86400
	earliest := started.Add(10*time.Minute).Unix() + 1
	slot := time.Unix(earliest+((offset-earliest)%86400+86400)%86400, 0).UTC()
	if slot.After(started.Add(24 * time.Hour)) {
		return slot.Add(-24*time.Hour + 10*time.Minute)
	}
	return slot
}

func schedule(row, fields doc, due time.Time) {
	if row["post_window"] == true {
		fields["post_window_due_at"], fields["due_at"] = due, docstore.DeleteField
	} else {
		fields["due_at"] = due
	}
}

// Sealed groups and delayed owner batches require a shared traversal.
func (r *purgeRun) single(ctx context.Context) error {
	rows, err := r.Docs.ScanCollection(ctx, docstore.GroupScan{Collection: batchJobs,
		Filters: []docstore.Filter{{Field: "uid", Operator: "==", Value: r.owner.uid}}, Fields: []string{"post_window", "progress", "lease_until"}, Limit: 16})
	if err != nil {
		return err
	}
	if len(rows) == 16 {
		return errUnsupported
	}
	for _, row := range rows {
		if row.Path == batchJobs+"/"+r.id {
			continue
		}
		if row.Fields["post_window"] == true {
			if r.delayed {
				return errUnsupported
			}
		} else if !r.delayed && !populated(row.Fields["progress"]) && !field[time.Time](row.Fields, "lease_until").After(r.started) {
			return errUnsupported
		}
	}
	return nil
}

func (r *purgeRun) beginDelayed(ctx context.Context) error {
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		row, err := r.owned(tx)
		if err != nil {
			return err
		}
		if row["owner_batch"] != nil || len(r.position) > 0 {
			return nil
		}
		return tx.Update(r.ref, doc{"owner_batch": doc{}})
	})
}

func sameArm(row doc) bool {
	prior := field[doc](row, "progress_arm")
	if len(prior) != 2 {
		return false
	}
	for _, k := range []string{"armed_at", "arm_revision"} {
		old, ok := prior[k]
		if !ok {
			return false
		}
		switch x := old.(type) {
		case nil, string, time.Time, int64:
			if x != row[k] {
				return false
			}
		default:
			return false
		}
	}
	return true
}
