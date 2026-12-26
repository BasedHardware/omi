package insightstore

import (
	"cmp"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"

	"golang.org/x/text/cases"
)

type edgeKey [3]string

type graphRecords struct {
	nodes []record
	edges []record
}

type graphMerge struct {
	nodes    map[string]record
	edges    map[edgeKey]record
	terms    map[string]map[string]bool
	retained map[string]bool
}

func mergeGraph(legacy graphRecords, assertions []assertion, citations map[string]bool) graphRecords {
	g := graphMerge{
		nodes: make(map[string]record), edges: make(map[edgeKey]record),
		terms: make(map[string]map[string]bool), retained: make(map[string]bool),
	}
	for _, a := range assertions {
		citations[a.memory] = true
	}
	g.addLegacy(legacy, citations)
	slices.SortFunc(assertions, func(a, b assertion) int {
		return cmp.Or(cmp.Compare(a.sequence, b.sequence), cmp.Compare(a.memory, b.memory), cmp.Compare(a.id, b.id))
	})
	for _, a := range assertions {
		g.addAssertion(a)
	}
	return g.records()
}

func (g graphMerge) addLegacy(legacy graphRecords, citations map[string]bool) {
	slices.SortStableFunc(legacy.nodes, func(a, b record) int {
		return cmp.Or(cmp.Compare(textField(a, "id"), textField(b, "id")), cmp.Compare(textField(a, "label"), textField(b, "label")))
	})
	for _, node := range legacy.nodes {
		id := textField(node, "id")
		if id == "" {
			continue
		}
		original := stringValues(node["memory_ids"])
		remaining := retainedIDs(original, citations)
		node["memory_ids"] = remaining
		g.retained[id] = g.retained[id] || len(original) == 0 || len(remaining) != 0
		g.addNode(id, node)
	}
	slices.SortStableFunc(legacy.edges, func(a, b record) int {
		return cmp.Or(compareEdges(keyForEdge(a), keyForEdge(b)), cmp.Compare(textField(a, "id"), textField(b, "id")))
	})
	for _, edge := range legacy.edges {
		key := keyForEdge(edge)
		if key[0] == "" || key[1] == "" || key[2] == "" {
			continue
		}
		original := stringValues(edge["memory_ids"])
		remaining := retainedIDs(original, citations)
		if len(original) != 0 && len(remaining) == 0 {
			continue
		}
		edge["memory_ids"] = remaining
		id := textField(edge, "id")
		if id == "" {
			id = deterministicEdgeID(key)
		}
		g.addEdge(key, edge, id, false)
	}
}

func (g graphMerge) addAssertion(a assertion) {
	resolved := make(map[string]string, len(a.nodes))
	slices.SortFunc(a.nodes, func(a, b record) int {
		return cmp.Or(cmp.Compare(textField(a, "label"), textField(b, "label")), cmp.Compare(textField(a, "id"), textField(b, "id")))
	})
	for _, node := range a.nodes {
		old := textField(node, "id")
		id := g.resolveNode(old, node)
		resolved[old], g.retained[id] = id, true
		g.addNode(id, node)
	}
	for _, edge := range a.edges {
		key := keyForEdge(edge)
		key[0], key[1] = resolved[key[0]], resolved[key[1]]
		g.addEdge(key, edge, deterministicEdgeID(key), true)
	}
}

func retainedIDs(ids []string, authoritative map[string]bool) []any {
	remaining := make([]any, 0, len(ids))
	for _, id := range ids {
		if !authoritative[id] {
			remaining = append(remaining, id)
		}
	}
	return remaining
}

func nodeTerms(node record) []string {
	terms := stringValues(node["aliases"])
	if label := strings.TrimSpace(textField(node, "label")); label != "" {
		terms = append(terms, label)
	}
	for i, term := range terms {
		terms[i] = cases.Fold().String(term)
	}
	return terms
}

func (g graphMerge) resolveNode(old string, node record) string {
	if g.nodes[old] != nil {
		return old
	}
	var resolved string
	for _, term := range nodeTerms(node) {
		for id := range g.terms[term] {
			if resolved == "" || id < resolved {
				resolved = id
			}
		}
	}
	if resolved == "" {
		return old
	}
	return resolved
}

func (g graphMerge) addNode(id string, incoming record) {
	node := g.nodes[id]
	if node == nil {
		node = maps.Clone(incoming)
	}
	for _, field := range []string{"label", "node_type"} {
		if !pyvalue.Truthy(node[field]) && pyvalue.Truthy(incoming[field]) {
			node[field] = incoming[field]
		}
	}
	node["id"] = id
	for _, field := range []string{"aliases", "memory_ids"} {
		node[field] = mergeStrings(node[field], incoming[field])
	}
	g.nodes[id] = node
	for _, term := range nodeTerms(node) {
		if g.terms[term] == nil {
			g.terms[term] = make(map[string]bool)
		}
		g.terms[term][id] = true
	}
}

func mergeStrings(left, right any) []any {
	ids := append(stringValues(left), stringValues(right)...)
	slices.Sort(ids)
	return retainedIDs(slices.Compact(ids), nil)
}

func keyForEdge(edge record) edgeKey {
	return edgeKey{textField(edge, "source_id"), textField(edge, "target_id"), textField(edge, "label")}
}

func compareEdges(a, b edgeKey) int {
	return cmp.Or(cmp.Compare(a[0], b[0]), cmp.Compare(a[1], b[1]), cmp.Compare(a[2], b[2]))
}

func deterministicEdgeID(key edgeKey) string {
	return "edge_" + contractID("canonical-graph-edge", record{"source_id": key[0], "target_id": key[1], "label": key[2]})[:24]
}

func (g graphMerge) addEdge(key edgeKey, incoming record, id string, canonical bool) {
	edge := g.edges[key]
	if edge == nil {
		edge = maps.Clone(incoming)
	} else if !canonical {
		id = min(id, textField(edge, "id"))
	}
	edge["id"], edge["source_id"], edge["target_id"], edge["label"] = id, key[0], key[1], key[2]
	edge["memory_ids"] = mergeStrings(edge["memory_ids"], incoming["memory_ids"])
	g.edges[key] = edge
}

func (g graphMerge) records() graphRecords {
	graph := graphRecords{nodes: make([]record, 0, len(g.nodes)), edges: make([]record, 0, len(g.edges))}
	for _, key := range slices.SortedFunc(maps.Keys(g.edges), compareEdges) {
		g.retained[key[0]], g.retained[key[1]] = true, true
		graph.edges = append(graph.edges, wireRecord(g.edges[key]))
	}
	for _, id := range slices.Sorted(maps.Keys(g.nodes)) {
		if g.retained[id] {
			graph.nodes = append(graph.nodes, wireRecord(g.nodes[id]))
		}
	}
	return graph
}

func wireRecord(row record) record {
	for key, value := range row {
		if stamp, ok := value.(time.Time); ok {
			row[key] = pyvalue.DateTime(stamp.UTC(), false)
		}
	}
	return row
}

func closedEdges(nodes, edges []record) []record {
	ids := make(map[string]bool, len(nodes))
	for _, node := range nodes {
		ids[textField(node, "id")] = true
	}
	result := make([]record, 0, len(edges))
	for _, edge := range edges {
		if ids[textField(edge, "source_id")] && ids[textField(edge, "target_id")] {
			result = append(result, edge)
		}
	}
	return result
}
