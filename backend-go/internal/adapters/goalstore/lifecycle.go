package goalstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (m mutation) focus(g goals.Document) (goals.Document, error) {
	if ended(g["status"]) {
		return nil, conflict("ended goals cannot be focused")
	}
	rank := m.w.Fields["focus_rank"]
	if g["status"] == "focused" && (rank == nil || rank == g["focus_rank"]) {
		return g, nil
	}
	rows, err := scanAll(m.tx.ScanChildren, m.parent, docstore.GroupScan{Collection: "goals", Fields: []string{"focus_rank"},
		Filters: []docstore.Filter{equal("status", "focused")}})
	if err != nil {
		return nil, err
	}
	occupied, count, replacement := focusPeers(rows, m.w.ID, m.w.Fields["replacement_goal_id"])

	if count >= 5 {
		if m.w.Fields["replacement_goal_id"] == nil {
			return nil, conflict("focus set is full; replacement_goal_id is required")
		}
		if replacement == nil {
			return nil, conflict("replacement_goal_id must name a focused goal")
		}
		if r, ok := replacement.Fields["focus_rank"].(int64); ok {
			occupied[r]--
		}
	}
	if rank == nil {
		rank = firstFreeRank(occupied)
	}
	if occupied[integer(rank)] > 0 {
		return nil, conflict("focus_rank is already occupied")
	}
	if count >= 5 {
		ref, err := goalRef(m.owner, rowID(*replacement))
		if err != nil {
			return nil, err
		}
		if err := m.tx.Update(ref, goals.Document{"status": "background", "focus_rank": nil, "updated_at": m.now}); err != nil {
			return nil, err
		}
	}
	return m.update(g, goals.Document{"status": "focused", "focus_rank": rank, "is_active": true})
}

func firstFreeRank(occupied map[int64]int) int64 {
	for rank := range int64(5) {
		if occupied[rank] == 0 {
			return rank
		}
	}
	return 0
}

func focusPeers(rows []docstore.ScanRow, target string, replacementID any) (map[int64]int, int, *docstore.ScanRow) {
	occupied := map[int64]int{}
	count := 0
	var replacement *docstore.ScanRow
	for i, row := range rows {
		id := rowID(row)
		if id == target {
			continue
		}
		count++
		if r, ok := row.Fields["focus_rank"].(int64); ok {
			occupied[r]++
		}
		if id == replacementID {
			replacement = &rows[i]
		}
	}
	return occupied, count, replacement
}

func (m mutation) lifecycle(g goals.Document, status, disposition any) (goals.Document, error) {
	if disposition == "detach" {
		if err := m.detach(); err != nil {
			return nil, err
		}
	}
	patch := goals.Document{"status": status, "focus_rank": nil, "relationship_disposition": disposition, "is_active": !ended(status), "ended_at": nil}
	if ended(status) {
		patch["ended_at"] = m.now
	}
	return m.update(g, patch)
}

func (m mutation) detach() error {
	const boundary = 450
	collections := []string{"action_items", "workstreams"}
	refs := make([]docstore.Ref, 0)
	for _, collection := range collections {
		rows, err := m.tx.ScanChildren(m.parent, docstore.GroupScan{Collection: collection, Fields: []string{"goal_id"},
			Filters: []docstore.Filter{equal("goal_id", m.w.ID)}, Limit: boundary})
		if err != nil {
			return err
		}
		if len(refs)+len(rows) >= boundary {
			return conflict("too many relationships to detach atomically")
		}
		for _, row := range rows {
			ref, err := docstore.Doc("users", m.owner, collection, rowID(row))
			if err != nil {
				return err
			}
			refs = append(refs, ref)
		}
	}
	for _, ref := range refs {
		if err := m.tx.Update(ref, goals.Document{"goal_id": nil, "updated_at": m.now}); err != nil {
			return err
		}
	}
	return nil
}
