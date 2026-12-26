package userstailstore

import (
	"context"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func belongs(d doc, cid string) bool {
	if d["conversation_id"] == cid || d["source_conversation_id"] == cid || field[doc](d, "item")["conversation_id"] == cid ||
		field[doc](d, "projection_binding")["target_conversation_id"] == cid || field[doc](d, "projection")["conversation_id"] == cid {
		return true
	}
	for _, list := range [][]any{field[[]any](d, "conversation_ids"), field[[]any](d, "source_conversation_ids"), field[[]any](field[doc](d, "source_alias_fallback"), "prior_dependencies")} {
		if slices.Contains(list, any(cid)) {
			return true
		}
	}
	for _, entry := range field[[]any](d, "entries") {
		if row, ok := entry.(doc); ok && row["conversation_id"] == cid {
			return true
		}
	}
	return false
}

func (r *purgeRun) discover(ctx context.Context, ns, table string, rows []docstore.ScanRow, found map[docstore.Ref]doc) error {
	if table == "jobs" {
		if err := r.projections(ctx, ns, rows); err != nil {
			return err
		}
	}
	for cid, job := range r.members {
		if e := associate(rows, found, cid, job, ns); e != nil {
			return e
		}
		if len(r.members) > 1 && len(found) > 0 {
			if err := r.mark(ctx, nil, found); err != nil {
				return err
			}
			clear(found)
		}
	}
	return nil
}

func (r *purgeRun) belongs(d doc) bool {
	for cid := range r.members {
		if belongs(d, cid) {
			return true
		}
	}
	return false
}

func (r *purgeRun) matches(table string, d doc, segments []string) (bool, error) {

	if r.belongs(d) {
		return true, nil
	}
	switch table {
	case "artifacts", "projections":
		return slices.Contains(segments, field[string](d, "segment_id")), nil
	case "intakes":
		ids := field[[]any](d, "segment_ids")
		hits := 0
		for _, v := range ids {
			id, ok := v.(string)
			if !ok {
				return false, errUnsupported
			}
			if slices.Contains(segments, id) {
				hits++
			}
		}
		return hits > 0, nil
	}
	return false, nil
}

func (r *purgeRun) dependents(ctx context.Context, table string, rows []docstore.ScanRow, segments []string) error {
	var matches []docstore.ScanRow
	for _, row := range rows {
		ok, err := r.matches(table, row.Fields, segments)
		if err != nil {
			return err
		}
		if ok {
			matches = append(matches, row)
		}
	}
	for len(matches) > 0 {
		err := r.unit(ctx, func(body context.Context, token string) error {
			start := r.Clock.Now()
			for i := range min(10, len(matches)) {
				if i > 0 && r.unitDone(start) {
					break
				}
				if err := r.remove(body, token, table, matches[0], segments); err != nil {
					return err
				}
				matches = matches[1:]
			}
			return nil
		})
		if err != nil {
			return err
		}
	}
	return nil
}

func remote(d doc) bool {
	return d["uri"] != nil || d["audio_uri"] != nil || field[doc](d, "result")["result_uri"] != nil
}

func (r *purgeRun) remove(ctx context.Context, token, table string, row docstore.ScanRow, segments []string) error {
	ref, err := docstore.Doc(path.Dir(row.Path), path.Base(row.Path))
	if err != nil {
		return err
	}
	if err = r.dependentObjects(ctx, token, table, row.Fields); err != nil {
		return err
	}
	pending := false
	err = r.erase(ctx, token, func(tx *docstore.Tx) error {
		var current doc
		version, e := tx.GetVersion(ref, &current)
		if e != nil {
			return e
		}
		if !version.Equal(row.UpdateTime) {
			return errUnsupported
		}
		if table == "coalesce_groups" {
			return r.releaseGroup(tx, ref, current, strings.TrimSuffix(path.Dir(row.Path), "_coalesce_groups"))
		}
		if table == "intakes" && walReceipt(current) {
			return r.releaseWAL(tx, ref, current)
		}
		if table == "intakes" && !r.belongs(row.Fields) {
			return r.trimIntake(tx, ref, strings.TrimSuffix(path.Dir(row.Path), "_intakes"), current, segments)
		}
		until := field[time.Time](current, "write_pending_until")
		pending = table == "artifacts" && until.After(r.Clock.Now())
		if pending {
			return tx.Update(ref, doc{"owner_id": r.owner.uid, "owner_key": r.key, "erasure_requested": true, "cleanup_after": until, "expires_at": docstore.DeleteField})
		}
		return tx.Delete(ref)
	})
	if err == nil && pending {
		return errPending
	}
	return err
}

func (r *purgeRun) projections(ctx context.Context, ns string, rows []docstore.ScanRow) error {
	refs := make([]docstore.Ref, len(rows))
	for i, row := range rows {
		ref, err := docstore.Doc(ns+"_results", path.Base(row.Path))
		if err != nil {
			return err
		}
		refs[i] = ref
	}
	results, err := r.lookup(ctx, refs)
	if err != nil {
		return err
	}
	for i, result := range results {
		if projection := field[doc](result.Fields, "projection"); len(projection) > 0 {
			rows[i].Fields["projection"] = projection
		}
	}
	return nil
}

func (r *purgeRun) unitDone(start time.Time) bool {
	return r.Clock.Now().Sub(start) >= 1500*time.Millisecond || r.expired()
}

func (r *purgeRun) releaseGroup(tx *docstore.Tx, ref docstore.Ref, row doc, ns string) error {
	if row["owner_id"] != r.owner.uid || row["owner_key"] != r.key {
		return errUnsupported
	}
	quotaRef, err := docstore.Doc(ns+"_coalesce_quota", "global")
	if err != nil {
		return err
	}
	var quota doc
	if _, err = tx.Get(quotaRef, &quota); err != nil {
		return err
	}
	if row["quota_released"] != true {
		owners := field[doc](quota, "owners")
		total, count := field[int64](quota, "groups"), field[int64](owners, r.key)
		if total <= 0 || count <= 0 {
			return errUnsupported
		}
		quota["groups"], owners[r.key] = total-1, count-1
		if count == 1 {
			delete(owners, r.key)
		}
		if err = tx.Set(quotaRef, quota); err != nil {
			return err
		}
	}
	return tx.Delete(ref)
}

func associate(rows []docstore.ScanRow, found map[docstore.Ref]doc, cid, job, ns string) error {
	for _, row := range rows {

		if !belongs(row.Fields, cid) {
			continue
		}
		id := path.Base(row.Path)
		ref, err := journalRef(job, ns, id)
		if err != nil {
			return err
		}
		found[ref] = doc{"namespace": ns, "segment_id": id}
	}
	return nil
}

func (r *purgeRun) dependentObjects(ctx context.Context, token, table string, d doc) error {
	if d["owner_id"] != nil && d["owner_id"] != r.owner.uid {
		return errUnsupported
	}
	if table == "intakes" {
		if walReceipt(d) {
			if d["owner_id"] != r.owner.uid {
				return errUnsupported
			}
			return r.eraseReferences(ctx, token, d)
		}
		if !r.belongs(d) {
			if remote(d) {
				return errUnsupported
			}
			return nil
		}
	}
	if table == "coalesce_groups" {
		return nil
	}
	return r.eraseReferences(ctx, token, d)
}
