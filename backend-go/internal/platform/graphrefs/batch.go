package graphrefs

import (
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type document = map[string]any

// Batch shares reads only inside one fenced transaction.
type Batch struct {
	Many func(string, []string) ([]docstore.Snapshot, error)
	docs map[string]map[string]document
}

// ErrBudget ends optional projection when the request allowance is spent.
var ErrBudget = errors.New("graph citation budget exhausted")

func (b *Batch) load(collection string, ids []string) error {
	if b.docs == nil {
		b.docs = make(map[string]map[string]document)
	}
	if b.docs[collection] == nil {
		b.docs[collection] = make(map[string]document)
	}
	missing := map[string]bool{}
	for _, id := range ids {
		if _, ok := b.docs[collection][id]; !ok && docstore.StorableID(id) {
			missing[id] = true
		}
	}
	if len(missing) == 0 {
		return nil
	}
	keys := slices.Sorted(maps.Keys(missing))
	rows, err := b.Many(collection, keys)
	if err != nil {
		return err
	}
	for i, key := range keys {
		b.docs[collection][key] = rows[i].Fields
	}
	return nil
}

func (b *Batch) get(parts ...string) (document, error) {
	if err := b.load(parts[0], parts[1:]); err != nil {
		return nil, err
	}
	return b.docs[parts[0]][parts[1]], nil
}

// Prepare fetches the first citation of each row in the group. Reading every
// citation at once can spend the whole request budget before any row resolves.
func (b *Batch) Prepare(rows []document) error { return b.prepare(rows, 1) }

func (b *Batch) prepare(rows []document, depth int) error {
	var ids, conversations, markers []string
	for _, row := range rows {
		memories, sources := sourceIDs(row["memory_ids"]), sourceIDs(row["conversation_ids"])
		if len(memories) > maxCitations || len(sources) > maxCitations {
			continue
		}
		ids = append(ids, memories[:min(depth, len(memories))]...)
		conversations = append(conversations, sources[:min(depth, len(sources))]...)
	}
	if err := b.prepareMemories(ids, false); err != nil {
		return err
	}
	if err := b.load("conversations", conversations); err != nil {
		return err
	}
	for _, id := range conversations {
		if c := b.docs["conversations"][id]; c != nil {
			stored := stringField(c, "id")
			markers = append(markers, id, stored)
		}
	}
	return b.load("deleted_conversations", markers)
}

func (b *Batch) prepareMemories(ids []string, legacyOnly bool) error {
	var next, legacy []string
	if err := b.load("memory_items", ids); err != nil {
		return err
	}
	for _, id := range ids {
		item := b.docs["memory_items"][id]
		if item == nil {
			legacy = append(legacy, id)
		} else if !legacyOnly && item["status"] == "superseded" {
			key := stringField(item, "superseded_by")
			next = append(next, key)
		}
	}
	if err := b.load("memory_items", next); err != nil {
		return err
	}
	if err := b.load("memory_historical_overrides", legacy); err != nil {
		return err
	}
	legacy = slices.DeleteFunc(legacy, func(id string) bool { return b.docs["memory_historical_overrides"][id] != nil })
	return b.load("memories", legacy)
}

// Supported checks a page row, including a terminal reached through a redirect.
func (b *Batch) Supported(row document) (bool, error) {
	for _, depth := range []int{1, maxCitations} {
		if err := b.prepare([]document{row}, depth); err != nil {
			return false, err
		}
		if live, err := supported(b.get, row, depth); err != nil || live {
			return live, err
		}
	}
	return false, nil
}

// Legacy returns the IDs to fence in the assertion-backed graph.
func (b *Batch) Legacy(ids []string) (map[string]bool, error) {
	if err := b.prepareMemories(ids, true); err != nil {
		return nil, err
	}
	blocked := map[string]bool{}
	for _, id := range ids {
		live, err := LiveMemory(b.get, id, true)
		if err != nil {
			return nil, err
		}
		blocked[id] = !live
	}
	return blocked, nil
}

// Related walks only incident edges in storage order. Each group can fill a
// complete page of people. The caller can skip further people and keep projects.
func (b *Batch) Related(rows []docstore.ScanRow, identities []string, include func(string) bool, visit func(string, document) error) error {
	for group := range slices.Chunk(rows, 30) {
		var targets []string
		var edges []document
		for _, r := range group {
			target := opposite(r.Fields, identities)
			if target != "" && include(target) {
				targets = append(targets, target)
				edges = append(edges, r.Fields)
			}
		}
		if err := b.Prepare(edges); err != nil {
			return err
		}
		for i, target := range targets {
			if include(target) {
				if err := visit(target, edges[i]); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

func opposite(row document, identities []string) string {
	source := stringField(row, "source_id")
	target := stringField(row, "target_id")
	if !slices.Contains(identities, source) {
		source, target = target, source
	}
	if !slices.Contains(identities, source) || slices.Contains(identities, target) {
		return ""
	}
	return target
}

func stringField(row document, key string) string {
	if value, ok := row[key].(string); ok {
		return value
	}
	return ""
}
