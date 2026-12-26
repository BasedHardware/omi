package stagedtaskstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Stage derives the synthetic legacy ID before the proposal discards source.
func (p Promoter) Stage(ctx context.Context, c apix.Call, row stagedtasks.Document) (stagedtasks.Document, error) {
	gen, err := p.ResolutionGeneration(ctx, c)
	if err != nil {
		return nil, err
	}
	identity := document{"description": strings.TrimSpace(stringField(row, "description")), "due_at": row["due_iso"]}
	for _, k := range []string{"priority", "source", "metadata", "category", "relevance_score"} {
		identity[k] = row[k]
	}
	encoded, err := canonical(identity)
	if err != nil {
		return nil, err
	}
	digest := sha256.Sum256([]byte(encoded))
	return p.createRow(ctx, c, gen, "compat-"+hex.EncodeToString(digest[:12]), row)
}

func (p Promoter) reject(ctx context.Context, c apix.Call, gen int64, d document, reason string) error {
	if d["status"] != "pending" {
		return nil
	}
	_, err := p.Resolve(ctx, c, stagedtasks.Resolution{CandidateID: stringField(d, "candidate_id"), Generation: gen, Status: stagedtasks.Rejected, Reason: reason})
	if errors.Is(err, stagedtasks.ErrResolutionMissing) {
		return nil
	}
	if errors.Is(err, stagedtasks.ErrResolutionGeneration) {
		return failure(409, "Task account generation changed")
	}
	if _, ok := errors.AsType[stagedtasks.ResolutionConflictError](err); ok {
		return failure(409, "Staged task Candidate cannot be rejected")
	}
	return err
}

// DeleteStage resolves a single public or historical ID and retires its evidence.
func (p Promoter) DeleteStage(ctx context.Context, c apix.Call, id string) error {
	gen, err := p.ResolutionGeneration(ctx, c)
	if err != nil {
		return err
	}
	candidate, err := New(p.docs).Candidate(ctx, c, id)
	if err != nil {
		return err
	}
	ids := stagedtasks.LegacyIDs(candidate)
	if !stagedtasks.Compatible(candidate) {
		rows, e := p.active(ctx, c, []string{id})
		if e != nil || rows[id] == nil {
			return e
		}
		candidate, e = p.createRow(ctx, c, gen, id, rows[id])
		if e != nil {
			return e
		}
		ids = []string{id}
	}
	if err = p.reject(ctx, c, gen, candidate, "legacy_delete"); err != nil {
		return err
	}
	slices.Sort(ids)
	for _, source := range slices.Compact(ids) {
		if err = p.retire(ctx, c, source); err != nil {
			return err
		}
	}
	return nil
}

func (p Promoter) active(ctx context.Context, c apix.Call, ids []string) (map[string]document, error) {
	result := map[string]document{}
	err := p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		for chunk := range slices.Chunk(ids, 100) {
			rows, err := tx.GetMany("staged_tasks", chunk)
			if err != nil {
				return err
			}
			for i, row := range rows {
				if row.Exists && !stagedtasks.Truthy(row.Fields["completed"]) {
					result[chunk[i]] = row.Fields
				}
			}
		}
		return nil
	})
	return result, err
}

// Scores replays request order after alias resolution, including repeated IDs.
func (p Promoter) Scores(ctx context.Context, c apix.Call, scores []stagedtasks.Score) error {
	gen, err := p.ResolutionGeneration(ctx, c)
	if err != nil || len(scores) == 0 {
		return err
	}
	byID := map[string]int64{}
	ids := []string{}
	for _, score := range scores {
		if _, exists := byID[score.ID]; !exists {
			ids = append(ids, score.ID)
		}
		byID[score.ID] = score.Value
	}
	matched, err := p.updateScores(ctx, c, gen, byID)
	if err != nil {
		return err
	}
	missing := slices.DeleteFunc(ids, func(id string) bool { return matched[id] })
	if len(missing) == 0 {
		return nil
	}
	rows, err := p.active(ctx, c, missing)
	if err != nil {
		return err
	}
	aliases := map[string]string{}
	resolved := map[string]int64{}
	for _, id := range missing {
		if rows[id] == nil {
			continue
		}
		d, e := p.createRow(ctx, c, gen, id, rows[id])
		if e != nil {
			return e
		}
		aliases[id] = stringField(d, "candidate_id")
		resolved[aliases[id]] = 0
	}
	if len(resolved) == 0 {
		return nil
	}
	for _, score := range scores {
		id := score.ID
		if alias, ok := aliases[id]; ok {
			id = alias
		}
		if _, ok := resolved[id]; ok {
			resolved[id] = score.Value
		}
	}
	_, err = p.updateScores(ctx, c, gen, resolved)
	return err
}

func (p Promoter) updateScores(ctx context.Context, c apix.Call, gen int64, scores map[string]int64) (map[string]bool, error) {
	var matched map[string]bool
	defer p.beginCandidateWrite(ctx, c.Tenant())()
	err := p.write(ctx, c, gen, func(w *promotionWrite) error {
		matched = map[string]bool{}
		patches := map[docstore.Ref]document{}
		for id, score := range scores {
			ref, e := docstore.Doc("users", w.uid, "candidates", id)
			if e != nil {
				return e
			}
			var raw document
			if _, e = w.tx.Get(ref, &raw); e != nil {
				return e
			}
			d := candidateDocument(raw, gen)
			if !stagedtasks.Compatible(d) {
				continue
			}
			matched[id] = true
			if d["status"] == "pending" {
				meta := object(d["compatibility"])
				patches[ref] = document{"compatibility": document{"metadata": meta["metadata"], "category": meta["category"], "relevance_score": score}}
			}
		}
		for ref, patch := range patches {
			if e := w.tx.Update(ref, patch); e != nil {
				return e
			}
		}
		return nil
	})
	return matched, err
}
