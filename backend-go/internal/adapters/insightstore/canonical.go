package insightstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const (
	nodeCollection      = "knowledge_nodes"
	edgeCollection      = "knowledge_edges"
	itemCollection      = "memory_items"
	assertionCollection = "memory_graph_assertions"
	graphLimit          = 500
)

type graphOwner struct {
	uid    string
	parent docstore.Ref
	head   docstore.Ref
}

func newGraphOwner(uid string) (graphOwner, error) {
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return graphOwner{}, err
	}
	head, err := child(uid, "memory_state", "head")
	return graphOwner{uid: uid, parent: parent, head: head}, err
}

func (o graphOwner) revision(row record, exists bool, err error) (revision, bool, error) {
	if err != nil || !exists {
		return revision{}, exists, err
	}
	generation, genOK := row["account_generation"].(int64)
	sequence, seqOK := row["commit_sequence"].(int64)
	commit := textField(row, "head_commit_id")
	if row["uid"] != o.uid || row["source"] != "memory_state_head" || row["schema_version"] != int64(1) ||
		!seqOK || !genOK || generation < 0 || sequence < 0 || commit == "" {
		return revision{}, true, errors.New("invalid canonical graph revision")
	}
	return revision{generation: generation, sequence: sequence, commit: commit}, true, nil
}

// CanonicalGraph reads a signed, revision-bound graph page.
func (s *Store) CanonicalGraph(ctx context.Context, call apix.Call, req insights.GraphQuery) (insights.GraphPage, error) {
	owner, err := newGraphOwner(call.Tenant())
	if err != nil {
		return insights.GraphPage{}, canonicalUnavailable(false)
	}
	now := s.clock.Now()
	var page insights.GraphPage
	err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var readErr error
		page, readErr = s.canonicalPage(tx, owner, req, now)
		return readErr
	})
	return page, graphFailure(err)
}

func graphFailure(err error) error {
	if err == nil || errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, context.Canceled) ||
		errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	if _, ok := errors.AsType[*apix.Error](err); ok {
		return err
	}
	return canonicalUnavailable(false)
}

func canonicalUnavailable(absent bool) *apix.Error {
	err := insights.Refuse(503, insights.Unavailable, "canonical_graph_unavailable")
	if absent {
		err.Header = map[string]string{"X-Omi-Knowledge-Graph-State": "unestablished"}
	}
	return err
}

func atlasScan(rev revision, limit int) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: itemCollection,
		Fields: []string{
			"uid", "memory_id", "status", "tier", "processing_state", "source_state", "account_generation",
			"sensitivity_labels", "promotion", "content", "updated_at", "captured_at", "graph_ready", "graph_assertion_id",
			"graph_plan_hash", "item_revision", "content_hash", "ledger_commit_id", "ledger_sequence",
			"subject_entity_id", "predicate", "arguments", "evidence",
		},
		Filters: []docstore.Filter{docstore.Equal("account_generation", rev.generation), docstore.Equal("tier", "long_term"),
			docstore.Equal("status", "active"), docstore.Equal("processing_state", "processed")},
		Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}},
		// Python's window: limit+1 rows (_read_canonical_graph_page_once).
		Limit: limit + 1, DocumentIDDescending: true,
	}
}

type atlasPage struct {
	assertions []assertion
	catalog    []record
	last       docstore.ScanRow
	hasMore    bool
}

func (s *Store) canonicalPage(tx docstore.TenantReadTx, owner graphOwner, req insights.GraphQuery, now time.Time) (insights.GraphPage, error) {
	var out insights.GraphPage
	if len(s.cursor.key) == 0 {
		return out, canonicalUnavailable(false)
	}
	var head record
	found, readErr := tx.Get([]string{"memory_state", "head"}, &head)
	rev, exists, err := owner.revision(head, found, readErr)
	if err != nil || !exists {
		return out, canonicalUnavailable(err == nil && !exists)
	}
	scan := atlasScan(rev, req.Limit)
	if req.Cursor != nil {
		updated, id, ok := s.cursor.decode(*req.Cursor, owner.uid, rev, now)
		if !ok {
			return out, insights.Refuse(400, insights.Invalid, "invalid_or_stale_cursor")
		}
		scan.After, scan.AfterPath = []any{updated}, "users/"+owner.uid+"/"+itemCollection+"/"+id
	}
	page, err := loadAtlas(tx, owner, req.Limit, scan)
	if err != nil {
		return out, err
	}
	if page.hasMore {
		updated, id, valid := atlasBoundary(page.last)
		if !valid || updated.UnixMicro() < 0 {
			return out, canonicalUnavailable(false)
		}
		token, err := s.cursor.encode(owner.uid, rev, now, updated, id)
		if err != nil {
			return out, err
		}
		out.NextCursor = &token
	}
	merged := mergeGraph(graphRecords{}, page.assertions, make(map[string]bool))
	out.Nodes, out.Edges, out.CatalogNodes, out.HasMore = merged.nodes, merged.edges, page.catalog, page.hasMore
	return out, nil
}

// loadAtlas scans windows until limit memories are visible or the atlas ends. Python's
// _read_canonical_graph_page_once has no scan cap, so neither does this: a page never comes
// back short while rows remain.
func loadAtlas(tx docstore.TenantReadTx, owner graphOwner, limit int, scan docstore.GroupScan) (atlasPage, error) {
	page := atlasPage{catalog: make([]record, 0, limit)}
	visible := 0
	for {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return page, err
		}
		for i, row := range rows {
			page.last = row
			shown, addErr := page.add(tx, owner.uid, row)
			if addErr != nil {
				return page, addErr
			}
			if shown {
				visible++
			}
			if visible == limit {
				page.hasMore, err = atlasHasMore(tx, scan, rows, i)
				return page, err
			}
		}
		if len(rows) < scan.Limit {
			return page, nil
		}
		scan, err = scan.AfterRow(page.last)
		if err != nil {
			return page, err
		}
	}
}

func atlasHasMore(tx docstore.TenantReadTx, scan docstore.GroupScan, rows []docstore.ScanRow, end int) (bool, error) {
	if end+1 < len(rows) {
		return true, nil
	}
	if len(rows) < scan.Limit {
		return false, nil
	}
	scan, err := scan.AfterRow(rows[end])
	if err != nil {
		return false, err
	}
	scan.Limit = 1
	more, err := tx.ScanChildren(nil, scan)
	return len(more) != 0, err
}

func atlasBoundary(row docstore.ScanRow) (time.Time, string, bool) {
	updated, ok := row.Fields["updated_at"].(time.Time)
	id := textField(row.Fields, "memory_id")
	return updated, id, ok && strings.TrimSpace(id) != "" && id == rowID(row.Path)
}

func (p *atlasPage) add(tx docstore.TenantReadTx, uid string, row docstore.ScanRow) (bool, error) {
	item := row.Fields
	updated, id, valid := atlasBoundary(row)
	if !valid || !catalogEligible(item, uid, id) {
		return false, nil
	}
	asserted := false
	if item["graph_ready"] == true {
		var data record
		exists, err := tx.Get([]string{assertionCollection, id}, &data)
		if err != nil {
			return false, err
		}
		if exists {
			if a, ok := parseAssertion(data, item, uid, id); ok {
				p.assertions = append(p.assertions, a)
				asserted = true
			}
		}
	}
	if content, ok := item["content"].(string); ok {
		p.catalog = append(p.catalog, catalogNode(item, id, content, updated))
		return true, nil
	}
	return asserted, nil
}

func catalogEligible(item record, uid, id string) bool {
	labels, labelsOK := item["sensitivity_labels"].([]any)
	promotion := docField(item, "promotion")
	if !activeItem(item, uid, id) || item["source_state"] != "active" || !labelsOK ||
		promotion == nil || promotion["is_locked"] == true || promotion["user_review"] == false {
		return false
	}
	for _, label := range labels {
		if _, ok := label.(string); !ok {
			return false
		}
	}
	return !restricted(labels)
}

func catalogNode(item record, id, content string, updated time.Time) record {
	label := strings.Join(strings.Fields(content), " ")
	if label == "" {
		label = "Untitled canonical memory"
	}
	runes := []rune(label)
	created := item["captured_at"]
	if !pyvalue.Truthy(created) {
		created = updated
	}
	return wireRecord(record{
		"id": "memory:" + id, "label": string(runes[:min(240, len(runes))]), "node_type": "concept",
		"aliases": []string{}, "memory_ids": []string{id}, "created_at": created, "updated_at": updated,
	})
}
