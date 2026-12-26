package userstailstore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) shard() string {
	digest := sha256.Sum256([]byte(r.owner.uid))
	return fmt.Sprintf("scheduler_%02d", digest[3]%64)
}

func (r *purgeRun) bindings(ctx context.Context, ns string) error {
	ids, err := r.journal(ctx, ns)
	if err != nil {
		return err
	}
	for page := range slices.Chunk(ids, 20) {
		for len(page) > 0 {
			err = r.unit(ctx, func(body context.Context, token string) error {
				count, e := r.eraseChunk(body, ns, token, page)
				if e != nil {
					return e
				}
				done := page[:count]
				page = page[count:]
				return r.clear(body, ns, done)
			})
			if err != nil {
				return err
			}
		}
		if err = r.mark(ctx, r.position, nil); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) binding(ctx context.Context, ns, token, id string) error {
	jobRef, err := docstore.Doc(ns+"_jobs", id)
	if err != nil {
		return err
	}
	resultRef, err := docstore.Doc(ns+"_results", id)
	if err != nil {
		return err
	}
	ownerRef, err := docstore.Doc(ns+"_owners", r.key)
	if err != nil {
		return err
	}
	return r.erase(ctx, token, func(tx *docstore.Tx) error {
		var job, result, owner doc
		for ref, dst := range map[docstore.Ref]*doc{jobRef: &job, resultRef: &result, ownerRef: &owner} {
			if _, e := tx.Get(ref, dst); e != nil {
				return e
			}
		}
		if remote(job) || remote(result) || job != nil && job["owner_key"] != r.key || result != nil && result["owner_key"] != r.key {
			return errUnsupported
		}
		return r.unlink(tx, ns, id, jobRef, resultRef, ownerRef, job, result, owner)
	})
}

func (r *purgeRun) unlink(tx *docstore.Tx, ns, id string, jobRef, resultRef, ownerRef docstore.Ref, job, result, owner doc) error {
	if job != nil {
		if e := r.detach(tx, ns, job); e != nil {
			return e
		}
		if e := tx.Delete(jobRef); e != nil {
			return e
		}
		if result == nil {
			result = field[doc](field[doc](job, "source_alias_fallback"), "log_slot")
		}
		if result == nil {
			return tx.Delete(resultRef)
		}
	} else if result == nil || result["projection_state"] == "erased" {
		return nil
	}
	return r.retain(tx, id, resultRef, ownerRef, result, owner)
}

func (r *purgeRun) retain(tx *docstore.Tx, id string, resultRef, ownerRef docstore.Ref, result, owner doc) error {
	if result["segment_id"] != id {
		return errUnsupported
	}
	erased := doc{"projection_state": "erased", "previous_segment_id": result["previous_segment_id"]}
	for _, key := range []string{"segment_id", "owner_key", "capture_at", "protocol_version", "log_sequence"} {
		if val, ok := result[key]; ok {
			erased[key] = val
		}
	}
	switch owner["projection_watermark"] {
	case result["previous_segment_id"]:
		if e := tx.Update(ownerRef, doc{"projection_watermark": id}); e != nil {
			return e
		}
		erased["expires_at"] = r.Clock.Now().Add(45 * 24 * time.Hour)
	case id:
		erased["expires_at"] = r.Clock.Now().Add(45 * 24 * time.Hour)
	}
	return tx.Set(resultRef, erased)
}

// Only detached terminal jobs are supported. Active queue edits need the scheduler's transaction.
func (r *purgeRun) detach(tx *docstore.Tx, ns string, job doc) error {
	if job["state"] != "result_ready" {
		return errUnsupported
	}
	controlRef, err := docstore.Doc(ns+"_control", r.shard())
	if err != nil {
		return err
	}
	queueRef, err := docstore.Doc(ns+"_queues", fmt.Sprintf("%v_%s", job["priority"], r.key))
	if err != nil {
		return err
	}
	var queue, control doc
	if _, err = tx.Get(controlRef, &control); err != nil {
		return err
	}
	if _, err = tx.Get(queueRef, &queue); err != nil {
		return err
	}
	if queue != nil {
		return errUnsupported
	}
	if len(control) == 0 {
		control = doc{"rings": doc{}}
	}
	return tx.Set(controlRef, control)
}
func (r *purgeRun) eraseChunk(body context.Context, ns, token string, page []string) (int, error) {
	start := r.Clock.Now()
	count := 0
	for _, id := range page[:min(10, len(page))] {
		if count > 0 && (r.Clock.Now().Sub(start) >= 1500*time.Millisecond || r.expired()) {
			break
		}
		if e := r.binding(body, ns, token, id); e != nil {
			return 0, e
		}
		count++
	}
	return count, nil
}
