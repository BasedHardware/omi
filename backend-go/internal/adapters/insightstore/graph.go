package insightstore

import (
	"context"
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	legacyEdgeLimit = 1000
	deleteConflict  = "Canonical knowledge graph state is derived from canonical memories and cannot be deleted or rebuilt directly."
	deleteUnknown   = "Knowledge graph state could not be verified right now, so it was left untouched. Please try again."
)

// Graph reads the canonical summary or the bounded legacy view.
func (s *Store) Graph(ctx context.Context, call apix.Call, _ struct{}) (insights.Graph, error) {
	const detail = "Internal Server Error"
	owner, err := newGraphOwner(call.Tenant())
	if err != nil {
		return insights.Graph{}, storageFailure(err, detail)
	}
	now := s.clock.Now()
	var out insights.Graph
	err = s.docs.FencedRead(ctx, call, owner.uid, func(tx *docstore.Tx) error {
		page, canonicalErr := s.canonicalPage(tx, owner, insights.GraphQuery{Limit: graphLimit}, now)
		if canonicalErr == nil {
			out = canonicalSummary(page)
			return nil
		}
		var unavailable *apix.Error
		if !errors.As(canonicalErr, &unavailable) || unavailable.Status != 503 {
			return canonicalErr
		}
		var legacyErr error
		out, legacyErr = legacyGraph(tx, owner)
		return legacyErr
	})
	return out, storageFailure(err, detail)
}

func canonicalSummary(page insights.GraphPage) insights.Graph {
	nodes := page.Nodes[:min(len(page.Nodes), graphLimit)]
	bounded := page.Edges[:min(len(page.Edges), graphLimit)]
	edges := closedEdges(nodes, bounded)
	return insights.Graph{
		Nodes: nodes, Edges: edges, NodeCount: len(nodes), EdgeCount: len(edges),
		NodeLimit: graphLimit, EdgeLimit: graphLimit,
		Truncated: page.HasMore || len(nodes) != len(page.Nodes) || len(edges) != len(page.Edges),
	}
}

func legacyGraph(tx *docstore.Tx, owner graphOwner) (insights.Graph, error) {
	var out insights.Graph
	legacy, rowsTruncated, err := legacyRows(tx, owner)
	if err != nil {
		return out, err
	}
	assertions, assertionTruncated, err := legacyAssertions(tx, owner)
	if err != nil {
		return out, err
	}
	citations, citationTruncated, err := authoritativeCitations(tx, owner.uid, legacy)
	if err != nil {
		return out, err
	}
	merged := mergeGraph(legacy, assertions, citations)
	nodes := merged.nodes[:min(graphLimit, len(merged.nodes))]
	edges := closedEdges(nodes, merged.edges)
	edges = edges[:min(legacyEdgeLimit, len(edges))]
	return insights.Graph{
		Nodes: nodes, Edges: edges, NodeCount: len(nodes), EdgeCount: len(edges),
		NodeLimit: graphLimit, EdgeLimit: legacyEdgeLimit,
		Truncated: rowsTruncated || assertionTruncated || citationTruncated ||
			len(nodes) != len(merged.nodes) || len(edges) != len(merged.edges),
	}, nil
}

func legacyRows(tx *docstore.Tx, owner graphOwner) (graphRecords, bool, error) {
	nodes, err := boundedRows(tx, owner.parent, nodeCollection, nil, graphLimit+1)
	if err != nil {
		return graphRecords{}, false, err
	}
	edges, err := boundedRows(tx, owner.parent, edgeCollection, nil, legacyEdgeLimit+1)
	if err != nil {
		return graphRecords{}, false, err
	}
	out := graphRecords{nodes: fieldsOf(nodes, graphLimit), edges: fieldsOf(edges, legacyEdgeLimit)}
	return out, len(nodes) > graphLimit || len(edges) > legacyEdgeLimit, nil
}

func boundedRows(tx *docstore.Tx, parent docstore.Ref, collection string, fields []string, count int) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: collection, Fields: fields, FullDocument: len(fields) == 0}
	rows := make([]docstore.ScanRow, 0)
	for len(rows) < count {
		scan.Limit = min(batchSize, count-len(rows))
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < scan.Limit {
			break
		}
		resume(&scan, page[len(page)-1])
	}
	return rows, nil
}

func fieldsOf(rows []docstore.ScanRow, limit int) []record {
	fields := make([]record, 0, min(limit, len(rows)))
	for _, row := range rows[:min(limit, len(rows))] {
		fields = append(fields, row.Fields)
	}
	return fields
}

func legacyAssertions(tx *docstore.Tx, owner graphOwner) ([]assertion, bool, error) {
	fields := []string{
		"schema_version", "assertion_id", "uid", "memory_id", "item_revision", "content_hash", "evidence_ids", "subject_entity_id",
		"predicate", "arguments", "subject", "object", "qualifiers", "graph_plan_hash", "commit_id", "commit_sequence", "status", "created_at",
	}
	rows, err := boundedRows(tx, owner.parent, assertionCollection, fields, graphLimit+1)
	if err != nil {
		return nil, false, err
	}
	result := make([]assertion, 0)
	for _, row := range rows[:min(len(rows), graphLimit)] {
		id := rowID(row.Path)
		if row.Fields["uid"] != owner.uid || row.Fields["memory_id"] != id {
			continue
		}
		ref, refErr := child(owner.uid, itemCollection, id)
		if refErr != nil {
			return nil, false, refErr
		}
		var item record
		exists, readErr := tx.Get(ref, &item)
		if readErr != nil {
			return nil, false, readErr
		}
		if exists {
			if a, valid := parseAssertion(row.Fields, item, owner.uid, id); valid {
				result = append(result, a)
			}
		}
	}
	return result, len(rows) > graphLimit, nil
}

func authoritativeCitations(tx *docstore.Tx, owner string, legacy graphRecords) (map[string]bool, bool, error) {
	cited := make(map[string]bool)
	for _, group := range [][]record{legacy.nodes, legacy.edges} {
		for _, row := range group {
			for _, id := range stringValues(row["memory_ids"]) {
				cited[id] = true
			}
		}
	}
	result := make(map[string]bool)
	if len(cited) == 0 {
		return result, false, nil
	}
	ref, err := child(owner, "memory_state", "apply_control")
	if err != nil {
		return nil, false, err
	}
	var control record
	hasControl, err := tx.Get(ref, &control)
	if err != nil || !hasControl {
		return result, false, err
	}
	for i, id := range slices.Sorted(maps.Keys(cited)) {
		if i >= graphLimit {
			result[id] = true
			continue
		}
		canonical, err := citationExists(tx, owner, id)
		if err != nil {
			return nil, false, err
		}
		result[id] = canonical
	}
	return result, len(cited) > graphLimit, nil
}

func citationExists(tx *docstore.Tx, owner, id string) (bool, error) {
	ref, err := child(owner, itemCollection, id)
	if err != nil {
		return false, err
	}
	var item record
	return tx.Get(ref, &item)
}

// DeleteGraph deletes only the owner’s unclaimed legacy graph.
func (s *Store) DeleteGraph(ctx context.Context, call apix.Call, _ struct{}) (insights.Status, error) {
	owner, err := newGraphOwner(call.Tenant())
	if err != nil {
		return insights.Status{}, insights.Refuse(503, insights.Unavailable, deleteUnknown)
	}
	for {
		count, err := s.deleteGraphBatch(ctx, call, owner)
		if err != nil {
			return insights.Status{}, graphDeleteFailure(err)
		}
		if count < batchSize {
			return insights.Status{Status: "deleted"}, nil
		}
	}
}

func graphDeleteFailure(err error) error {
	if _, ok := errors.AsType[*apix.Error](err); ok {
		return err
	}
	return storageFailure(err, "Internal Server Error")
}

func (s *Store) deleteGraphBatch(ctx context.Context, call apix.Call, owner graphOwner) (int, error) {
	var count int
	err := s.docs.Fenced(ctx, call, owner.uid, func(tx *docstore.Tx) error {
		if err := owner.requireLegacy(tx); err != nil {
			return err
		}
		nodes, err := scanGraphDelete(tx, owner.parent, nodeCollection, batchSize)
		if err != nil {
			return err
		}
		var edges []docstore.ScanRow
		if remaining := batchSize - len(nodes); remaining > 0 {
			edges, err = scanGraphDelete(tx, owner.parent, edgeCollection, remaining)
			if err != nil {
				return err
			}
		}
		count = len(nodes) + len(edges)
		if err := deleteRows(tx, owner.uid, nodeCollection, nodes); err != nil {
			return err
		}
		return deleteRows(tx, owner.uid, edgeCollection, edges)
	})
	return count, err
}

func scanGraphDelete(tx *docstore.Tx, parent docstore.Ref, collection string, limit int) ([]docstore.ScanRow, error) {
	return tx.ScanChildren(parent, docstore.GroupScan{Collection: collection, Fields: []string{"id"}, Limit: limit})
}

func deleteRows(tx *docstore.Tx, owner, collection string, rows []docstore.ScanRow) error {
	for _, row := range rows {
		ref, err := child(owner, collection, rowID(row.Path))
		if err != nil {
			return err
		}
		if err := tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}

func (o graphOwner) requireLegacy(tx *docstore.Tx) error {
	_, exists, err := o.revision(tx)
	if err != nil {
		return insights.Refuse(503, insights.Unavailable, deleteUnknown)
	}
	if exists {
		return insights.Refuse(409, insights.Conflict, deleteConflict)
	}
	asserted, err := tx.HasChildren(o.parent, assertionCollection)
	if err != nil {
		return insights.Refuse(503, insights.Unavailable, deleteUnknown)
	}
	if asserted {
		return insights.Refuse(409, insights.Conflict, deleteConflict)
	}
	return nil
}
