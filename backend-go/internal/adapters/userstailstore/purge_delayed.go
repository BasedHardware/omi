package userstailstore

import (
	"context"
	"maps"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func delayedDue(row doc, now time.Time) bool {
	key := "due_at"
	if _, present := row["post_window_due_at"]; present {
		key = "post_window_due_at"
	}
	scheduled := field[time.Time](row, key)
	return row["post_window"] == true && !scheduled.IsZero() && !scheduled.After(now) && !field[time.Time](row, "lease_until").After(now) && !delayedSlot(field[string](row, "uid"), row).After(now)
}

func unfinished(row doc) bool {
	p := field[doc](row, "progress")
	return row["post_window"] == true && len(p) > 0 && (len(p) != 1 || p["ns"] != int64(0)) && sameArm(row)
}

func (r *purgeRun) delayedPeers(ctx context.Context) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: batchJobs, Limit: 500, Filters: []docstore.Filter{{Field: "uid", Operator: "==", Value: r.owner.uid}},
		Fields: []string{"uid", "post_window", "post_window_started_at", "post_window_due_at", "due_at", "lease_until", "progress", "progress_arm", "armed_at", "arm_revision"}}
	var peers []docstore.ScanRow
	for range 4 {
		rows, err := r.Docs.ScanCollection(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if path.Base(row.Path) == r.id || row.Fields["post_window"] != true {
				continue
			}
			if field[time.Time](row.Fields, "lease_until").After(r.Clock.Now()) {
				return nil, errBusy
			}
			peers = append(peers, row)
		}
		if len(rows) < scan.Limit {
			break
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
	return peers, nil
}

func (r *purgeRun) beginDelayed(ctx context.Context) error {
	peers, err := r.delayedPeers(ctx)
	if err != nil {
		return err
	}
	var due []docstore.ScanRow
	var cursors []string
	now := r.Clock.Now()
	for _, peer := range peers {
		if unfinished(peer.Fields) {
			cursors = append(cursors, path.Base(peer.Path))
		}
		if delayedDue(peer.Fields, now) {
			due = append(due, peer)
		}
	}
	slices.SortFunc(due, func(a, b docstore.ScanRow) int {
		if cmp := delayedOrder(a.Fields, now).Compare(delayedOrder(b.Fields, now)); cmp != 0 {
			return cmp
		}
		return strings.Compare(a.Path, b.Path)
	})
	if len(cursors) > 0 {
		if err = r.fold(ctx, cursors[:min(len(cursors), 200)]); err != nil {
			return err
		}
	}
	return r.enroll(ctx, due[:min(len(due), 200)], now)
}

func delayedOrder(row doc, now time.Time) time.Time {
	for _, k := range []string{"post_window_started_at", "post_window_due_at", "due_at"} {
		if t := field[time.Time](row, k); !t.IsZero() {
			return t
		}
	}
	return now
}

func (r *purgeRun) fold(ctx context.Context, ids []string) error {
	var folded map[string]docstore.Ref
	err := r.fenced(ctx, func(tx *docstore.Tx) error {
		row, err := r.owned(tx)
		if err != nil {
			return err
		}
		if !unfinished(row) {
			return errBusy
		}
		folded, err = r.foldable(tx, ids)
		if err != nil {
			return err
		}
		for _, ref := range folded {
			if err = tx.Update(ref, doc{"progress": doc{"ns": 0}, "owner_batch": docstore.DeleteField}); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return err
	}
	// Replay discovers bindings again only after the rewind commits.
	for job := range folded {
		if err = r.clearJournal(ctx, job); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) enroll(ctx context.Context, due []docstore.ScanRow, now time.Time) error {
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		row, err := r.owned(tx)
		if err != nil {
			return err
		}
		batch := field[doc](row, "owner_batch")
		r.members = map[string]string{r.cid: r.id}
		r.delivery = nil
		if batch != nil {
			return r.addDelayed(tx, batch, slices.Sorted(maps.Keys(batch)))
		}
		if unfinished(row) {
			return nil
		}
		batch = doc{}
		changes := map[docstore.Ref]doc{}
		if err = r.collectDelayed(tx, due, now, batch, changes); err != nil {
			return err
		}
		var order []string
		for _, entry := range due {
			id := path.Base(entry.Path)
			if batch[id] != nil {
				order = append(order, id)
			}
		}
		if err = r.addDelayed(tx, batch, order); err != nil {
			return err
		}
		for ref, fields := range changes {
			if err = tx.Update(ref, fields); err != nil {
				return err
			}
		}
		return tx.Update(r.ref, doc{"owner_batch": batch})
	})
}

func (r *purgeRun) addDelayed(tx *docstore.Tx, batch doc, order []string) error {
	if len(batch) > 200 {
		return errUnsupported
	}
	for _, id := range order {
		cid := field[string](field[doc](batch, id), "conversation_id")
		exists, err := r.hasIntent(tx, cid)
		if err != nil {
			return err
		}
		if exists && r.members[cid] == "" {
			r.delivery = append(r.delivery, cid)
			r.members[cid] = r.id
		}
	}
	return nil
}

func (r *purgeRun) finishDelayed(tx *docstore.Tx, batch doc, release bool, now time.Time) error {
	if !r.delayed || r.kind != "batch_purge" {
		return tx.Delete(r.ref)
	}
	changes := map[docstore.Ref]doc{}
	for id := range batch {
		ref, err := docstore.Doc(batchJobs, id)
		if err != nil {
			return err
		}
		var row doc
		if _, err = tx.Get(ref, &row); err != nil {
			return err
		}
		if row == nil {
			continue
		}
		member := field[doc](batch, id)
		if id == r.id || row["uid"] != r.owner.uid || row["conversation_id"] != member["conversation_id"] {
			return errUnsupported
		}
		if !release && row["armed_at"] == member["armed_at"] && row["arm_revision"] == member["arm_revision"] {
			changes[ref] = nil
		} else {
			fields := doc{}
			schedule(row, fields, now)
			changes[ref] = fields
		}
	}
	return r.applyDelayed(tx, changes)
}

func (r *purgeRun) applyDelayed(tx *docstore.Tx, changes map[docstore.Ref]doc) error {
	for ref, fields := range changes {
		if fields == nil {
			if err := tx.Delete(ref); err != nil {
				return err
			}
		} else if err := tx.Update(ref, fields); err != nil {
			return err
		}
	}
	return tx.Delete(r.ref)
}

func (r *purgeRun) journals() []string {
	if r.scan == nil {
		return []string{r.id}
	}
	return slices.Collect(maps.Values(r.members))
}

func (r *purgeRun) foldable(tx *docstore.Tx, ids []string) (map[string]docstore.Ref, error) {
	refs := make(map[string]docstore.Ref)
	for _, id := range ids {
		ref, e := docstore.Doc(batchJobs, id)
		if e != nil {
			return nil, e
		}
		var peer doc
		if _, e = tx.Get(ref, &peer); e != nil {
			return nil, e
		}
		if peer["uid"] != r.owner.uid || !unfinished(peer) || field[time.Time](peer, "lease_until").After(r.Clock.Now()) {
			continue
		}
		refs[id] = ref
	}
	return refs, nil
}

func (r *purgeRun) collectDelayed(tx *docstore.Tx, due []docstore.ScanRow, now time.Time, batch doc, changes map[docstore.Ref]doc) error {
	for _, candidate := range due {
		id := path.Base(candidate.Path)
		ref, e := docstore.Doc(batchJobs, id)
		if e != nil {
			return e
		}
		var other doc
		version, e := tx.GetVersion(ref, &other)
		if e != nil {
			return e
		}
		if other["uid"] != r.owner.uid || !delayedDue(other, now) {
			continue
		}
		member := arm(other)
		member["conversation_id"] = other["conversation_id"]
		batch[id] = member
		fields := doc{"generation": max(field[int64](other, "generation")+1, version.UnixMicro()), "attempts": 0}
		schedule(other, fields, now.Add(6*time.Hour))
		changes[ref] = fields
	}
	return nil
}

func (r *purgeRun) checkFolded(tx *docstore.Tx, id string) error {
	ref, err := docstore.Doc(batchJobs, id)
	if err != nil {
		return err
	}
	var row doc
	if _, err = tx.Get(ref, &row); err != nil {
		return err
	}
	cursor := field[doc](row, "progress")
	if row["uid"] != r.owner.uid || row["post_window"] != true || field[time.Time](row, "lease_until").After(r.Clock.Now()) || len(cursor) != 1 || cursor["ns"] != int64(0) || !sameArm(row) {
		return errBusy
	}
	return nil
}
