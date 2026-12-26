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
	gen, err := p.ResolutionGeneration(ctx, c)
	if err != nil {
		return nil, err
	}
	key := "staged-clear:v1:" + strconv.FormatInt(gen, 10) + ":" + c.Tenant()
	cursor := p.resume(ctx, c.Tenant(), key)
	counted := map[string]bool{}
	limit := clearPageSize
	if cursor.phase == "candidates" {
		cursor, limit, err = p.clearCandidates(ctx, c, gen, cursor, counted)
		if err != nil {
			return nil, err
		}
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

func (p Promoter) clearCandidates(ctx context.Context, c apix.Call, gen int64, cursor clearCursor, counted map[string]bool) (clearCursor, int, error) {
	page, err := p.page(ctx, c, "candidates", cursor.after, clearPageSize)
	if err != nil {
		return cursor, 0, err
	}
	remaining := clearPageSize
	for _, snapshot := range page {
		if remaining == 0 {
			return cursor, 0, nil
		}
		d := candidateDocument(snapshot.Fields, gen)
		if !stagedtasks.Compatible(d) {
			cursor.after = path.Base(snapshot.Path)
			cursor.evidence = ""
			continue
		}
		if d["status"] == "pending" {
			if err = p.reject(ctx, c, gen, d, "legacy_clear"); err != nil {
				return cursor, 0, err
			}
			counted[stringField(d, "candidate_id")] = true
		}
		ids := stagedtasks.LegacyIDs(d)
		slices.Sort(ids)
		ids = slices.DeleteFunc(slices.Compact(ids), func(id string) bool { return id <= cursor.evidence || !docstore.StorableID(id) })
		chunk := ids[:min(remaining, len(ids))]
		removed, e := p.retireActive(ctx, c, chunk)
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
		if stagedtasks.Truthy(row.Fields["completed"]) {
			continue
		}
		id := path.Base(row.Path)
		d, e := p.createRow(ctx, c, gen, id, row.Fields)
		if e != nil {
			return clearCursor{}, e
		}
		if err = p.reject(ctx, c, gen, d, "legacy_clear"); err != nil {
			return clearCursor{}, err
		}
		if err = p.retire(ctx, c, id); err != nil {
			return clearCursor{}, err
		}
		counted[stringField(d, "candidate_id")] = true
	}
	if len(rows) > limit {
		return clearCursor{phase: "staged_tasks", after: path.Base(rows[limit-1].Path)}, nil
	}
	return clearCursor{}, nil
}

func (p Promoter) retireActive(ctx context.Context, c apix.Call, chunk []string) (bool, error) {
	if len(chunk) == 0 {
		return false, nil
	}
	rows, err := p.active(ctx, c, chunk)
	if err != nil {
		return false, err
	}
	for _, id := range chunk {
		if rows[id] != nil {
			if err = p.retire(ctx, c, id); err != nil {
				return false, err
			}
		}
	}
	return len(rows) > 0, nil
}
