package reviewstore

import (
	"cmp"
	"context"
	"errors"
	"path"
	"slices"
	"strings"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type associations struct {
	projection
	seen     map[string]bool
	selected []review.Entity
	group    []review.Entity
}

// ConversationEntities fills chips from explicit associations before searching citations.
func (s *Store) ConversationEntities(ctx context.Context, call apix.Call, id, platform, version string) (review.EntityList, error) {
	ctx, cancel := context.WithTimeout(ctx, s.readTime)
	defer cancel()
	owner := call.Tenant()
	deadline := s.clock.Now().Add(s.readTime)
	var result review.EntityList
	var payload string
	if s.HistoryPayload != nil {
		if value, on := s.HistoryPayload(ctx, call); on {
			payload = value
		}
	}
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		base := projection{
			tx: tx, remaining: min(s.pageLimit, 768), deadline: deadline, now: s.clock.Now,
			nodes: map[string]map[string]any{}, terminals: map[string]review.Entity{}}
		p := associations{projection: base,
			seen: map[string]bool{}, selected: []review.Entity{},
		}
		row, err := p.conversation(s, owner, id)
		if err != nil {
			return err
		}
		if s.PageHistory != nil && payload != "" && s.PageHistory(tx, owner, platform, version, payload)(row) {
			e := entityError(402, "A paid plan is required to access this conversation.")
			e.Header = map[string]string{"X-Omi-Lock-Reason": "history"}
			return e
		}
		result, err = p.collect(row, id)
		return err
	})
	if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
		e := entityError(503, "entity_read_budget_exhausted")
		e.Header = map[string]string{"X-Omi-List-Truncated": "true"}
		return result, e
	}
	return result, err
}

func (p *associations) collect(row map[string]any, id string) (review.EntityList, error) {
	ids, err := associatedIDs(row)
	if err != nil {
		return review.EntityList{}, err
	}
	if err = p.prepareNodes(ids[:min(len(ids), 100)]); err == nil {
		for _, candidate := range ids {
			if err = p.consider(candidate); err != nil || p.overCandidateLimit() {
				break
			}
		}
	}
	p.rankGroup()
	if err == nil && len(p.selected) < 4 && len(p.seen) < 100 {
		err = p.citations(id)
		p.rankGroup()
	}
	if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
		p.partial = true
		err = nil
	}
	orderEntities(p.selected)
	return review.EntityList{Entities: p.selected, Truncated: p.partial || len(p.seen) >= 100 && len(p.selected) < 4}, err
}

// prepareNodes shares the same source batches for explicit chips and graph citations.
func (p *projection) prepareNodes(ids []any) error {
	var keys []string
	seen := map[string]bool{}
	for _, raw := range ids {
		key := text(raw)
		if _, ok := p.nodes[key]; !ok && !seen[key] && docstore.StorableID(key) {
			keys = append(keys, key)
			seen[key] = true
		}
	}
	if len(keys) > 1 {
		docs, err := p.many("knowledge_nodes", keys)
		if err != nil {
			return err
		}
		for i, key := range keys {
			p.nodes[key] = docs[i].Fields
		}
	}
	var rows []map[string]any
	for _, raw := range ids {
		if node := p.nodes[text(raw)]; node["node_type"] == "organization" {
			rows = append(rows, node)
		}
	}
	return p.citationsBatch().Prepare(rows)
}

func (p *projection) conversation(s *Store, owner, id string) (map[string]any, error) {
	raw, err := p.get("conversations", id)
	if err != nil {
		return nil, err
	}
	missing := entityError(404, "Conversation not found")
	if len(raw) == 0 {
		return nil, missing
	}
	stored := raw["id"]
	raw["id"] = id
	row, err := p.prepareRow(s, owner, id, raw)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, missing
	}
	if p.remaining < 0 {
		return nil, ErrEntityBudget
	}
	ids := []string{id}
	if truthy(stored) && stored != id {
		if !docstore.StorableID(text(stored)) {
			return nil, entityError(503, "Conversation temporarily unavailable")
		}
		ids = append(ids, text(stored))
	}
	deleted, err := p.removed(ids)
	if err != nil {
		return nil, entityError(503, "Conversation temporarily unavailable")
	}
	for _, key := range ids {
		if deleted[key] {
			return nil, missing
		}
	}
	return row, nil
}

func orderEntities(rows []review.Entity) {
	fold := cases.Fold()
	slices.SortFunc(rows, func(a, b review.Entity) int {
		if (a.Type == "person") != (b.Type == "person") {
			if a.Type == "person" {
				return 1
			}
			return -1
		}
		return cmp.Or(strings.Compare(fold.String(a.Name), fold.String(b.Name)), strings.Compare(a.ID, b.ID))
	})
}

// Rank each source independently before applying the four-chip cap.
func (p *associations) rankGroup() {
	orderEntities(p.group)
	p.selected = append(p.selected, p.group[:min(len(p.group), 4-len(p.selected))]...)
	p.group = nil
}

func (p *associations) overCandidateLimit() bool { return len(p.seen) > 100 }

func (p *associations) consider(raw any) error {
	id, ok := raw.(string)
	if !ok {
		if _, unhashable := raw.(map[string]any); unhashable || list(raw) != nil || truthy(raw) {
			return review.MalformedProjection()
		}
		return nil
	}
	if p.seen[id] {
		return nil
	}
	p.seen[id] = true
	if p.overCandidateLimit() {
		p.partial = true
		return nil
	}
	ref, err := p.resolve(id)
	if p.skipOversizedBatch(err) {
		return nil
	}
	if err != nil {
		return err
	}
	if ref.ID != "" && !slices.Contains(p.selected, ref) && !slices.Contains(p.group, ref) {
		p.group = append(p.group, ref)
	}
	return nil
}

func (p *associations) citations(id string) error {
	memories, err := p.scan(docstore.Stream{
		Collection: "memories", Fields: []string{"memory_id"}, Limit: min(101, max(1, p.remaining/4)),
		Filters: []docstore.Filter{{Field: "memory_id", Operator: "==", Value: id}},
	})
	if err != nil {
		return err
	}
	// Strict list budgets charge an empty query before sizing the node scan.
	if len(memories) == 0 {
		p.remaining--
	}
	referenced := map[string]bool{}
	for _, m := range memories {
		referenced[path.Base(m.Path)] = true
	}
	nodes, err := p.scan(docstore.Stream{
		Collection: "knowledge_nodes", Limit: min(501, max(1, p.remaining*3/4)),
		Fields: []string{"id", "node_type", "label", "redirect_entity_id", "conversation_ids", "memory_ids"},
	})
	if err != nil {
		return err
	}
	for _, n := range nodes {
		key := path.Base(n.Path)
		if _, ok := p.nodes[key]; !ok {
			p.nodes[key] = n.Fields
		}
	}
	return p.considerCitations(nodes[:min(len(nodes), 500)], id, referenced)
}

func (p *associations) considerCitations(nodes []docstore.ScanRow, id string, referenced map[string]bool) error {
	var candidates []any
	for _, n := range nodes {
		matches, err := cited(n.Fields, id, referenced)
		if err != nil {
			return err
		}
		if !matches {
			continue
		}
		v, ok := n.Fields["id"]
		if !ok {
			return review.MalformedProjection()
		}
		candidates = append(candidates, v)
		if len(candidates) == 100 {
			break
		}
	}
	if err := p.prepareNodes(candidates); err != nil {
		return err
	}
	for _, v := range candidates {
		if err := p.consider(v); err != nil || p.overCandidateLimit() {
			return err
		}
	}
	return nil
}

func cited(node map[string]any, id string, memories map[string]bool) (bool, error) {
	if v, exists := node["conversation_ids"]; exists {
		switch ids := v.(type) {
		case []any:
			if slices.Contains(ids, any(id)) {
				return true, nil
			}
		case string:
			if strings.Contains(ids, id) {
				return true, nil
			}
		case map[string]any:
			if _, ok := ids[id]; ok {
				return true, nil
			}
		default:
			return false, review.MalformedProjection()
		}
	}
	return citesMemory(node, memories)
}

func citesMemory(node map[string]any, memories map[string]bool) (bool, error) {
	value, exists := node["memory_ids"]
	if !exists {
		return false, nil
	}
	switch ids := value.(type) {
	case []any:
		for _, key := range ids {
			switch key.(type) {
			case []any, map[string]any:
				return false, review.MalformedProjection()
			}
			if memories[text(key)] {
				return true, nil
			}
		}
	case string:
		return strings.ContainsFunc(ids, func(r rune) bool { return memories[string(r)] }), nil
	case map[string]any:
		for key := range ids {
			if memories[key] {
				return true, nil
			}
		}
	default:
		return false, review.MalformedProjection()
	}
	return false, nil
}
