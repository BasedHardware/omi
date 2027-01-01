package stagedtaskstore

import (
	"context"
	"encoding/json"
	"path"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const clearPageSize = 25

type clearCursor struct{ phase, after, evidence string }

func (p Promoter) version(ctx context.Context, uid string) (string, error) {
	v, found, err := p.redis.Get(ctx, compatibilityVersionKey(uid))
	if !found {
		return "None", err
	}
	return "b'" + v + "'", err
}

func (p Promoter) resume(ctx context.Context, uid, key string) clearCursor {
	var saved []string
	raw, ok, err := p.redis.Get(ctx, key)
	if err == nil && ok && json.Unmarshal([]byte(raw), &saved) == nil && len(saved) == 4 {
		if version, e := p.version(ctx, uid); e == nil && version == saved[0] {
			return clearCursor{saved[1], saved[2], saved[3]}
		}
	}
	return clearCursor{phase: "candidates"}
}

func (p Promoter) checkpoint(ctx context.Context, uid, key string, next clearCursor) error {
	if next.phase == "" {
		_, err := p.redis.Del(ctx, key)
		return err
	}
	version, err := p.version(ctx, uid)
	if err != nil {
		return err
	}
	parts := []string{version, next.phase, next.after, next.evidence}
	for i, v := range parts {
		encoded, e := canonical(v)
		if e != nil {
			return e
		}
		parts[i] = encoded
	}
	_, err = p.redis.Do(ctx, "SET", key, "["+strings.Join(parts, ", ")+"]", "EX", "3600")
	return err
}

// Clear spends a shared raw-row budget on Candidates first, then remaining history.
func (p Promoter) Clear(ctx context.Context, c apix.Call) (stagedtasks.Document, error) {
	var gen int64
	var key string
	var cursor clearCursor
	var counted map[string]bool
	var blocked bool
	var limit int
	var finish func()
	err := p.writeCurrent(ctx, c, func(w *promotionWrite) error {
		gen = w.gen
		key = "staged-clear:v1:" + strconv.FormatInt(gen, 10) + ":" + w.uid
		cursor = p.resume(ctx, w.uid, key)
		counted = map[string]bool{}
		limit = clearPageSize
		blocked = false
		if cursor.phase != "candidates" {
			return nil
		}
		var updates clearChanges
		var e error
		cursor, limit, e = w.clearCandidates(cursor, counted, &updates)
		if e != nil {
			return e
		}
		blocked = updates.blocked
		if finish == nil && (blocked || len(updates.reject)+len(updates.remove) > 0) {
			finish = p.beginCandidateWrite(ctx, w.uid)
		}
		return updates.commit(w)
	})
	if finish != nil {
		finish()
	}
	if err != nil {
		return nil, err
	}
	if blocked {
		return nil, failure(409, "Staged task Candidate cannot be rejected")
	}
	if cursor.phase == "staged_tasks" {
		cursor, err = p.clearHistory(ctx, c, gen, cursor.after, limit, counted)
		if err != nil {
			return nil, err
		}
	}
	if err = p.checkpoint(ctx, c.Tenant(), key, cursor); err != nil && cursor.phase != "" {
		return nil, failure(503, "Retry staged task clear")
	}
	return stagedtasks.Document{"status": "ok", "deleted_count": len(counted), "has_more": cursor.phase != ""}, nil
}

func (p Promoter) page(ctx context.Context, c apix.Call, collection, after string, limit int) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: collection, FullDocument: true, Limit: limit}
	if after != "" {
		if !docstore.StorableID(after) {
			return nil, docstore.ErrPath
		}
		scan.AfterPath = "users/" + c.Tenant() + "/" + collection + "/" + after
	}
	var rows []docstore.ScanRow
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		rows, e = tx.ScanChildren(nil, scan)
		return e
	})
	return rows, err
}

// Read claims and evidence before queuing the page writes. A busy claim
// stops the page, preserving decisions for earlier rows.
type clearChanges struct {
	reject, remove []docstore.Ref
	blocked        bool
}

func (u *clearChanges) commit(w *promotionWrite) error {
	for _, ref := range u.reject {
		if err := w.tx.Update(ref, document{"status": "rejected", "resolution_reason": "legacy_clear", "resolved_at": w.now, "expires_at": nil}); err != nil {
			return err
		}
	}
	for _, ref := range u.remove {
		if err := w.tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}

func (w *promotionWrite) clearCandidates(cursor clearCursor, counted map[string]bool, updates *clearChanges) (clearCursor, int, error) {
	page, err := w.candidatePage(cursor)
	if err != nil {
		return cursor, 0, err
	}
	remaining := clearPageSize
	for _, snapshot := range page {
		if remaining == 0 {
			return cursor, 0, nil
		}
		d := candidateDocument(snapshot.Fields, w.gen)
		if !stagedtasks.Compatible(d) {
			cursor.after = path.Base(snapshot.Path)
			cursor.evidence = ""
			continue
		}
		id := stringField(d, "candidate_id")
		if d["status"] == "pending" {
			if err := updates.rejectPending(w, id, path.Base(snapshot.Path)); err != nil || updates.blocked {
				return cursor, 0, err
			}
			counted[id] = true
		}
		ids := remainingEvidence(d, cursor.evidence)
		chunk := ids[:min(remaining, len(ids))]
		removed, e := updates.active(w, chunk)
		if e != nil {
			return cursor, 0, e
		}
		if removed && cursor.evidence == "" {
			counted[stringField(d, "candidate_id")] = true
		}
		remaining -= len(chunk)
		if len(chunk) < len(ids) {
			cursor.evidence = chunk[len(chunk)-1]
			return cursor, 0, nil
		}
		cursor.after = path.Base(snapshot.Path)
		cursor.evidence = ""
	}
	if len(page) == clearPageSize {
		return cursor, 0, nil
	}
	return clearCursor{phase: "staged_tasks"}, clearPageSize - len(page), nil
}

func (p Promoter) clearHistory(ctx context.Context, c apix.Call, gen int64, after string, limit int, counted map[string]bool) (clearCursor, error) {
	rows, err := p.page(ctx, c, "staged_tasks", after, limit+1)
	if err != nil {
		return clearCursor{}, err
	}
	for _, row := range rows[:min(limit, len(rows))] {
		if pyvalue.Truthy(row.Fields["completed"]) {
			continue
		}
		id := path.Base(row.Path)
		d, e := p.retireHistorical(ctx, c, gen, id, row.Fields, "legacy_clear")
		if e != nil {
			return clearCursor{}, e
		}
		counted[stringField(d, "candidate_id")] = true
	}
	if len(rows) > limit {
		return clearCursor{phase: "staged_tasks", after: path.Base(rows[limit-1].Path)}, nil
	}
	return clearCursor{}, nil
}

func (u *clearChanges) active(w *promotionWrite, ids []string) (bool, error) {
	removed := false
	for _, id := range ids {
		row, err := w.get("staged_tasks", id)
		if err != nil {
			return false, err
		}
		if row == nil || pyvalue.Truthy(row["completed"]) {
			continue
		}
		ref, err := docstore.Doc("users", w.uid, "staged_tasks", id)
		if err != nil {
			return false, err
		}
		if !slices.Contains(u.remove, ref) {
			u.remove = append(u.remove, ref)
			removed = true
		}
	}
	return removed, nil
}

func (u *clearChanges) rejectPending(w *promotionWrite, id, rowID string) error {
	claim, e := w.get("candidate_resolution_claims", id)
	if e != nil {
		return e
	}
	if claimBlocksResolution(claim, w.now) {
		u.blocked = true
		return nil
	}
	ref, e := docstore.Doc("users", w.uid, "candidates", id)
	if e != nil {
		return e
	}
	if id != rowID {
		return errMalformedCandidate
	}
	u.reject = append(u.reject, ref)
	return nil
}

func (w *promotionWrite) candidatePage(cursor clearCursor) ([]docstore.ScanRow, error) {
	parent, err := docstore.Doc("users", w.uid)
	if err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{Collection: "candidates", FullDocument: true, Limit: clearPageSize}
	if cursor.after != "" {
		if !docstore.StorableID(cursor.after) {
			return nil, docstore.ErrPath
		}
		scan.AfterPath = "users/" + w.uid + "/candidates/" + cursor.after
	}
	return w.tx.ScanChildren(parent, scan)
}

func remainingEvidence(d document, after string) []string {
	ids := stagedtasks.LegacyIDs(d)
	slices.Sort(ids)
	ids = slices.DeleteFunc(slices.Compact(ids), func(id string) bool { return id <= after || !docstore.StorableID(id) })
	return ids
}
