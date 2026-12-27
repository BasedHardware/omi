package usercontentstore

import (
	"context"
	"maps"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// LearningRefsDisabled matches the producer's default-on response refresh.
func LearningRefsDisabled(value string) bool {
	switch strings.ToLower(value) {
	case "false", "0", "off":
		return true
	}
	return false
}

func learningIDs(rows []record) []string {
	var ids []string
	seen := map[string]bool{}
	for _, row := range rows {
		refs := storedField[[]record](row["memories_learned"])
		for _, ref := range refs[:min(len(refs), 3)] {
			id := storedField[string](ref["memory_id"])
			if !seen[id] && docstore.StorableID(id) && strings.TrimSpace(id) == id {
				ids = append(ids, id)
				seen[id] = true
			}
		}
	}
	return ids
}

// The optional refresh has its own deadline. Never cancel the authoritative
// recap read or share a Firestore transaction between workers.
func (s *Store) refreshLearning(ctx context.Context, c apix.Call, rows []record) {
	if s.DisableLearningRefs {
		return
	}
	ids := learningIDs(rows)
	if len(ids) == 0 {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	results := map[string]record{}
	owner := c.Tenant()
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		docs, readErr := tx.GetMany("memory_items", ids)
		if readErr != nil {
			return readErr
		}
		canonical := make(map[string]record, len(ids))
		for i, id := range ids {
			canonical[id] = docs[i].Fields
		}
		pending := directLearning(ids, canonical, owner, results)
		s.resolveCards(ctx, tx, owner, pending, canonical, results)
		return nil
	})
	if err == nil || ctx.Err() != nil {
		applyLearning(rows, results)
	}
}

// One three-card detail uses the batch snapshot. Larger pages split across
// at most four fenced reads and keep only answers completed by the deadline.
func (s *Store) resolveCards(ctx context.Context, tx docstore.TenantReadTx, owner string, ids []string, canonical, results map[string]record) {
	var groups []map[string]record
	resolve := func(snapshot docstore.TenantReadTx, group []string, dest map[string]record) {
		for _, id := range group {
			item, known := s.resolveLearning(ctx, snapshot, canonical, owner, id)
			if ctx.Err() != nil {
				return
			}
			if known {
				dest[id] = item
			}
		}
	}
	var workers sync.WaitGroup
	size := max(3, (len(ids)+3)/4)
	for len(ids) > size {
		group := ids[:size]
		ids = ids[size:]
		cards := map[string]record{}
		groups = append(groups, cards)
		workers.Go(func() {
			live := publicOwner{owner: owner, canceled: ctx.Err}
			err := s.docs.ReadTenant(ctx, live, func(snapshot docstore.TenantReadTx) error {
				resolve(snapshot, group, cards)
				return nil
			})
			if err != nil && ctx.Err() == nil {
				clear(cards)
			}
		})
	}
	resolve(tx, ids, results)
	workers.Wait()
	for _, cards := range groups {
		maps.Copy(results, cards)
	}
}

func directLearning(ids []string, canonical map[string]record, owner string, results map[string]record) []string {
	var pending []string
	for _, id := range ids {
		row := canonical[id]
		next, unique := learningSuccessor(row, id)
		if row["status"] == "active" && unique && next == "" && learningIdentity(row, owner, id, true) {
			if item, valid := activeLearning(row, id); valid {
				results[id] = item
			}
			continue
		}
		pending = append(pending, id)
	}
	return pending
}
