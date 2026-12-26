package userstailstore

import (
	"fmt"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) detach(tx *docstore.Tx, ns, id string, job doc) error {
	controlRef, err := docstore.Doc(ns+"_control", r.shard())
	if err != nil {
		return err
	}
	priority, ok := job["priority"].(int64)
	if !ok {
		return errUnsupported
	}
	key := fmt.Sprintf("%d_%s", priority, r.key)
	queueRef, err := docstore.Doc(ns+"_queues", key)
	if err != nil {
		return err
	}
	var control, queue doc
	if _, err = tx.Get(controlRef, &control); err != nil {
		return err
	}
	if _, err = tx.Get(queueRef, &queue); err != nil {
		return err
	}
	if len(control) == 0 {
		control = doc{"rings": doc{}}
	}
	switch job["state"] {
	case "ready":
		if err = r.unlinkReady(tx, ns, id, job, queue); err != nil {
			return err
		}
	case "allowance_held":
		if err = r.releaseAllowance(tx, ns); err != nil {
			return err
		}
	case "result_ready":
	default:
		return errUnsupported
	}
	if err = updateRing(tx, queueRef, key, control, queue); err != nil {
		return err
	}
	return tx.Set(controlRef, control)
}

// Walk the locked FIFO instead of resolving a predecessor in an unfenced query.
// A longer or inconsistent chain needs the scheduler's transactional index.
func (r *purgeRun) unlinkReady(tx *docstore.Tx, ns, id string, job, queue doc) error {
	head := field[string](queue, "head")
	if head == "" {
		return errUnsupported
	}
	next := field[string](job, "next")
	if head == id {
		queue["head"] = next
		if queue["tail"] == id {
			queue["tail"] = ""
		}
		return nil
	}
	for range 100 {
		ref, err := docstore.Doc(ns+"_jobs", head)
		if err != nil {
			return err
		}
		var prior doc
		if _, err = tx.Get(ref, &prior); err != nil {
			return err
		}
		if prior["state"] != "ready" || prior["owner_key"] != r.key || prior["priority"] != job["priority"] {
			return errUnsupported
		}
		if prior["next"] == id {
			if queue["tail"] == id {
				queue["tail"] = head
			}
			return tx.Update(ref, doc{"next": next})
		}
		head = field[string](prior, "next")
	}
	return errUnsupported
}

func updateRing(tx *docstore.Tx, ref docstore.Ref, key string, control, queue doc) error {
	if len(queue) == 0 {
		return nil
	}
	if populated(queue["head"]) {
		return tx.Set(ref, queue)
	}
	rings := field[doc](control, "rings")
	for id, v := range rings {
		ring, ok := v.([]any)
		if !ok {
			return errUnsupported
		}
		rings[id] = slices.DeleteFunc(ring, func(entry any) bool { return entry == key })
	}
	return tx.Delete(ref)
}

func (r *purgeRun) releaseAllowance(tx *docstore.Tx, ns string) error {
	ref, err := docstore.Doc(ns+"_allowance_holds", r.key)
	if err != nil {
		return err
	}
	var hold doc
	if found, e := tx.Get(ref, &hold); e != nil || !found || len(hold) == 0 {
		return e
	}
	left := max(0, field[int64](hold, "held_count")-1)
	hold["held_count"], hold["active"] = left, left > 0
	return tx.Set(ref, hold)
}

func walReceipt(d doc) bool {
	return d["kind"] == "record_wal_file" || d["kind"] == "record_wal_reservation"
}

func (r *purgeRun) releaseWAL(tx *docstore.Tx, ref docstore.Ref, d doc) error {
	if d["owner_id"] != r.owner.uid {
		return errUnsupported
	}
	if d["quota_bytes"] == nil {
		return tx.Delete(ref)
	}
	charge := field[int64](d, "quota_bytes")
	if charge <= 0 {
		return errUnsupported
	}
	updates := map[docstore.Ref]doc{}
	for _, name := range []string{"global_v1", "owner_" + r.key} {
		ledger, err := docstore.Doc("batch_pipeline_prod_intakes", "wal_capacity_"+name)
		if err != nil {
			return err
		}
		var counts doc
		if _, err = tx.Get(ledger, &counts); err != nil {
			return err
		}
		size, files := field[int64](counts, "bytes"), field[int64](counts, "files")
		if counts["schema"] != "record_wal_capacity_v1" || size < charge || files < 1 || files == 1 && size != charge {
			return errUnsupported
		}
		updates[ledger] = doc{"schema": counts["schema"], "bytes": size - charge, "files": files - 1}
	}
	for ledger, counts := range updates {
		if counts["files"] == int64(0) {
			if err := tx.Delete(ledger); err != nil {
				return err
			}
		} else if err := tx.Set(ledger, counts); err != nil {
			return err
		}
	}
	return tx.Delete(ref)
}
