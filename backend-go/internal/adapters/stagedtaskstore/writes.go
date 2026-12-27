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
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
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
	var gen int64
	var candidate, legacy document
	err := New(p.docs).read(ctx, c, func(tx docstore.TenantReadTx, generation int64) error {
		gen = generation
		var raw document
		if _, e := tx.Get([]string{"candidates", id}, &raw); e != nil {
			return e
		}
		candidate = candidateDocument(raw, gen)
		if stagedtasks.Compatible(candidate) {
			return nil
		}
		_, e := tx.Get([]string{"staged_tasks", id}, &legacy)
		return e
	})
	if err != nil {
		return err
	}
	ids := stagedtasks.LegacyIDs(candidate)
	if !stagedtasks.Compatible(candidate) {
		if legacy == nil || pyvalue.Truthy(legacy["completed"]) {
			return nil
		}
		_, err = p.retireHistorical(ctx, c, gen, id, legacy, "legacy_delete")
		return err
	}
	if err = p.reject(ctx, c, gen, candidate, "legacy_delete"); err != nil {
		return err
	}
	return p.retire(ctx, c, ids...)
}

// Scores replays request order after alias resolution, including repeated IDs.
func (p Promoter) Scores(ctx context.Context, c apix.Call, scores []stagedtasks.Score) error {
	if len(scores) == 0 {
		return nil
	}
	byID := map[string]int64{}
	last := map[string]int{}
	ids := []string{}
	for i, score := range scores {
		if _, ok := byID[score.ID]; !ok {
			ids = append(ids, score.ID)
		}
		byID[score.ID] = score.Value
		last[score.ID] = i
	}
	rows, gen, err := p.updateScores(ctx, c, byID, nil)
	if err != nil {
		return err
	}
	ids = slices.DeleteFunc(ids, func(id string) bool { return rows[id] == nil })
	// A failed materialization preserves the proposals already created but
	// applies no alias scores. Only the last resolution can include its score.
	resolved := map[string]int64{}
	for i, id := range ids {
		var finish func(*promotionWrite, document) error
		if i == len(ids)-1 {
			finish = func(_ *promotionWrite, d document) error {
				target := stringField(d, "candidate_id")
				index := max(last[id], last[target])
				d["compatibility"] = scorePatch(d, scores[index].Value)["compatibility"]
				return nil
			}
		}
		d, e := p.materializeRow(ctx, c, gen, id, rows[id], finish)
		if e != nil {
			return e
		}
		target := stringField(d, "candidate_id")
		last[target] = max(last[id], last[target])
		if finish != nil {
			delete(resolved, target)
		} else if d["status"] == "pending" {
			resolved[target] = scores[last[target]].Value
		}
	}
	if len(resolved) > 0 {
		_, _, err = p.updateScores(ctx, c, resolved, &gen)
	}
	return err
}

func scorePatch(d document, score int64) document {
	meta := object(d["compatibility"])
	return document{"compatibility": document{"metadata": meta["metadata"], "category": meta["category"], "relevance_score": score}}
}

// Read sparse candidate IDs as a set. The first pass also fetches legacy
// rows for misses, before writing any direct scores.
func (p Promoter) updateScores(ctx context.Context, c apix.Call, scores map[string]int64, expected *int64) (map[string]document, int64, error) {
	var rows map[string]document
	var gen int64
	defer p.beginCandidateWrite(ctx, c.Tenant())()
	err := p.writeCurrent(ctx, c, func(w *promotionWrite) error {
		gen = w.gen
		if expected != nil && *expected != gen {
			return failure(409, "Task account generation changed")
		}
		var e error
		rows, e = w.applyScores(scores, expected == nil)
		return e
	})
	return rows, gen, err
}

func (w *promotionWrite) scoreRows(scores map[string]int64) (map[docstore.Ref]string, map[docstore.Ref]map[string]any, error) {
	parent, err := docstore.Doc("users", w.uid)
	if err != nil {
		return nil, nil, err
	}
	refs := make([]docstore.Ref, 0, len(scores))
	ids := map[docstore.Ref]string{}
	for id := range scores {
		ref, e := docstore.Doc("users", w.uid, "candidates", id)
		if e != nil {
			return nil, nil, e
		}
		refs = append(refs, ref)
		ids[ref] = id
	}
	candidates, err := w.tx.ExistingChildren(parent, "candidates", refs)
	if err != nil {
		return nil, nil, err
	}
	return ids, candidates, nil
}

func (w *promotionWrite) applyScores(scores map[string]int64, legacy bool) (map[string]document, error) {
	ids, candidates, err := w.scoreRows(scores)
	if err != nil {
		return nil, err
	}
	rows := map[string]document{}
	patches := map[docstore.Ref]document{}
	for ref, id := range ids {
		d := candidateDocument(candidates[ref], w.gen)
		if stagedtasks.Compatible(d) {
			if d["status"] == "pending" {
				patches[ref] = scorePatch(d, scores[id])
			}
		} else if legacy {
			row, e := w.get("staged_tasks", id)
			if e != nil {
				return nil, e
			}
			if row != nil && !pyvalue.Truthy(row["completed"]) {
				rows[id] = row
			}
		}
	}
	for ref, patch := range patches {
		if e := w.tx.Update(ref, patch); e != nil {
			return nil, e
		}
	}
	return rows, nil
}

// A historical row aliases an existing Candidate or creates a new one. Check
// the claim before writing. A busy claim leaves materialization committed,
// and only a terminal decision permits the separate history cleanup.
func (p Promoter) retireHistorical(ctx context.Context, c apix.Call, gen int64, id string, row document, reason string) (document, error) {
	var blocked bool
	d, err := p.materializeRow(ctx, c, gen, id, row, func(w *promotionWrite, d document) error {
		claim, e := w.get("candidate_resolution_claims", stringField(d, "candidate_id"))
		if e != nil {
			return e
		}
		blocked = claimBlocksResolution(claim, w.now)
		if !blocked {
			d["status"], d["resolution_reason"], d["resolved_at"], d["expires_at"] = "rejected", reason, w.now, nil
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	if blocked && d["status"] == "pending" {
		return nil, failure(409, "Staged task Candidate cannot be rejected")
	}
	return d, p.retire(ctx, c, id)
}
