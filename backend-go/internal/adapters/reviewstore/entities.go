package reviewstore

import (
	"cmp"
	"context"
	"errors"
	"path"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PrepareConversation applies the same transcript, speaker and visibility
// rules as the conversation reader in the caller's existing snapshot.
type PrepareConversation func(tx docstore.TenantReadTx, owner, id string, raw map[string]any, remaining int, deadline time.Time, parts func(map[string]any) ([]any, error)) (map[string]any, int, error)

// WithConversation binds the shared row decoder and Review's 768-document ceiling.
func (s *Store) WithConversation(limit int, duration time.Duration, prepare PrepareConversation) *Store {
	if limit <= 0 {
		limit = 768
	}
	s.pageLimit = min(limit, 1536)
	s.maxReads, s.readTime, s.prepare = min(limit, 768), duration, prepare
	return s
}

// ErrEntityBudget stops projection. Only an exhausted visibility check is a 503.
var ErrEntityBudget = errors.New("review: entity read budget exhausted")

type projection struct {
	tx           docstore.TenantReadTx
	remaining    int
	deadline     time.Time
	now          func() time.Time
	nodes        map[string]map[string]any
	terminals    map[string]review.Entity
	seen         map[string]bool
	selected     []review.Entity
	partial      bool
	missing      string
	subtitle     any
	organization string
}

func entityError(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: review.EntityRead, Detail: detail}
}

// ConversationEntities fills chips from explicit associations before searching citations.
func (s *Store) ConversationEntities(ctx context.Context, call apix.Call, id string) (review.EntityList, error) {
	ctx, cancel := context.WithTimeout(ctx, s.readTime)
	defer cancel()
	owner := call.Tenant()
	deadline := s.clock.Now().Add(s.readTime)
	var result review.EntityList
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		p := projection{
			tx: tx, remaining: s.maxReads, deadline: deadline, now: s.clock.Now,
			nodes: map[string]map[string]any{}, terminals: map[string]review.Entity{},
			seen: map[string]bool{}, selected: []review.Entity{},
		}
		row, err := p.conversation(s, owner, id)
		if err != nil {
			return err
		}
		ids, err := associatedIDs(row)
		if err != nil {
			return err
		}
		err = p.group(ids)
		if err == nil && len(p.selected) < 4 && len(p.seen) < 100 {
			var citations []any
			citations, err = p.citations(id)
			if err == nil {
				err = p.group(citations)
			}
		}
		if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
			p.partial = true
			err = nil
		}
		orderEntities(p.selected)
		result = review.EntityList{Entities: p.selected, Truncated: p.partial || len(p.seen) >= 100 && len(p.selected) < 4}
		return err
	})
	if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
		e := entityError(503, "entity_read_budget_exhausted")
		e.Header = map[string]string{"X-Omi-List-Truncated": "true"}
		return result, e
	}
	return result, err
}

func (p *projection) get(keys ...string) (map[string]any, error) {
	if p.remaining <= 0 || p.deadline.Sub(p.now()) <= 50*time.Millisecond {
		return nil, ErrEntityBudget
	}
	p.remaining--
	var fields map[string]any
	_, err := p.tx.Get(keys, &fields)
	return fields, err
}

func (p *projection) conversation(s *Store, owner, id string) (map[string]any, error) {
	raw, err := p.get("conversations", id)
	if err != nil {
		return nil, err
	}
	missing := entityError(404, "Conversation not found")
	if raw == nil {
		return nil, missing
	}
	ids := []string{id}
	if stored := raw["id"]; truthy(stored) && stored != id {
		if !docstore.StorableID(text(stored)) {
			return nil, entityError(503, "Conversation temporarily unavailable")
		}
		ids = append(ids, text(stored))
	}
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
	if len(ids) > p.remaining {
		return nil, entityError(503, "Conversation temporarily unavailable")
	}
	p.remaining -= len(ids)
	deleted, err := p.tx.DeletedConversations(ids)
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

func associatedIDs(row map[string]any) ([]any, error) {
	ids := slices.Clone(list(row["entity_ids"]))
	if str, ok := row["entity_ids"].(string); ok {
		for _, r := range str {
			ids = append(ids, string(r))
		}
	} else if truthy(row["entity_ids"]) && ids == nil {
		return nil, review.MalformedProjection()
	}
	for _, v := range list(row["transcript_segments"]) {
		seg, ok := v.(map[string]any)
		if !ok {
			return nil, review.MalformedProjection()
		}
		if pid := text(seg["person_id"]); pid != "" {
			ids = append(ids, "person:"+pid)
		}
	}
	if truthy(row["workstream_id"]) {
		ids = append(ids, row["workstream_id"])
	}
	return ids, nil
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

func (p *projection) group(ids []any) error {
	group := []review.Entity{}
	defer func() {
		orderEntities(group)
		p.selected = append(p.selected, group[:min(len(group), 4-len(p.selected))]...)
	}()
	for _, raw := range ids {
		id, ok := raw.(string)
		if !ok {
			if truthy(raw) {
				return review.MalformedProjection()
			}
			continue
		}
		if p.seen[id] {
			continue
		}
		if len(p.seen) >= 100 {
			p.partial = true
			break
		}
		p.seen[id] = true
		ref, err := p.resolve(id)
		if err != nil {
			return err
		}
		if ref.ID != "" && !slices.Contains(p.selected, ref) && !slices.Contains(group, ref) {
			group = append(group, ref)
		}
	}
	return nil
}

func (p *projection) resolve(id string) (review.Entity, error) {
	p.missing = "Entity not found"
	visited := map[string]bool{}
	for {
		if id == "" || strings.Contains(id, "/") || utf8.RuneCountInString(id) > 128 {
			p.missing = "Invalid entity id"
			return review.Entity{}, nil
		}
		node, cached := p.nodes[id]
		if !cached {
			var err error
			node, err = p.get("knowledge_nodes", id)
			if err != nil {
				return review.Entity{}, err
			}
			p.nodes[id] = node
		}
		if !truthy(node["redirect_entity_id"]) {
			if ref, ok := p.terminals[id]; ok {
				return ref, nil
			}
			ref, err := p.terminal(id, node)
			p.terminals[id] = ref
			return ref, err
		}
		if visited[id] || len(visited) >= 8 {
			return review.Entity{}, entityError(409, "Entity redirect cycle")
		}
		visited[id] = true
		id = text(node["redirect_entity_id"])
	}
}

func (p *projection) terminal(id string, node map[string]any) (review.Entity, error) {
	p.subtitle, p.organization = node["subtitle"], text(node["organization_id"])
	if pid, ok := strings.CutPrefix(id, "person:"); ok {
		p.missing = "Person not found"
		if pid == "" {
			return review.Entity{}, review.MalformedProjection()
		}
		person, err := p.get("people", pid)
		if err != nil || len(person) == 0 || person["is_dismissed"] == true {
			return review.Entity{}, err
		}
		p.subtitle = person["subtitle"]
		if !truthy(p.subtitle) {
			p.subtitle = person["role"]
		}
		if org := text(person["organization_id"]); org != "" {
			p.organization = org
		}
		return namedEntity(id, "person", person["name"])
	}
	project, err := p.get("workstreams", id)
	if err != nil {
		return review.Entity{}, err
	}
	if len(project) > 0 && project["status"] != "deleted" && project["status"] != "cancelled" {
		state, err := p.get("task_intelligence_control", "state")
		if err != nil || !matchesGeneration(project, accountGeneration(state)) {
			p.missing = "Project generation changed"
			return review.Entity{}, err
		}
		p.subtitle = project["objective"]
		return namedEntity(id, "project", project["title"])
	}
	if node["node_type"] == "organization" {
		label, exists := node["label"]
		if !exists {
			label = id
		}
		return namedEntity(id, "organization", label)
	}
	return review.Entity{}, nil
}

func namedEntity(id, kind string, value any) (review.Entity, error) {
	name, ok := value.(string)
	if !ok {
		return review.Entity{}, review.MalformedProjection()
	}
	return review.Entity{ID: id, Type: kind, Name: name}, nil
}

func (p *projection) scan(q docstore.Stream) ([]docstore.ScanRow, error) {
	if p.remaining <= 0 || p.deadline.Sub(p.now()) <= 50*time.Millisecond {
		return nil, ErrEntityBudget
	}
	var rows []docstore.ScanRow
	err := p.tx.StreamChildren(q, func(r docstore.ScanRow) (bool, error) {
		rows = append(rows, r)
		return false, nil
	})
	p.remaining -= len(rows)
	if len(rows) == q.Limit {
		p.partial = true
	}
	return rows, err
}

func (p *projection) citations(id string) ([]any, error) {
	memories, err := p.scan(docstore.Stream{Collection: "memories", Fields: []string{"memory_id"}, Limit: min(101, max(1, p.remaining/4)), Filters: []docstore.Filter{{Field: "memory_id", Operator: "==", Value: id}}})
	if err != nil {
		return nil, err
	}
	referenced := map[string]bool{}
	for _, m := range memories {
		referenced[path.Base(m.Path)] = true
	}
	nodes, err := p.scan(docstore.Stream{Collection: "knowledge_nodes", Fields: []string{"id", "node_type", "label", "redirect_entity_id", "conversation_ids", "memory_ids"}, Limit: min(501, max(1, p.remaining*3/4))})
	if err != nil {
		return nil, err
	}
	var ids []any
	for i, n := range nodes {
		key := path.Base(n.Path)
		if _, ok := p.nodes[key]; !ok {
			p.nodes[key] = n.Fields
		}
		if i >= 500 {
			continue
		}
		matches, err := cited(n.Fields, id, referenced)
		if err != nil {
			return nil, err
		}
		if matches {
			v, ok := n.Fields["id"]
			if !ok {
				return nil, review.MalformedProjection()
			}
			ids = append(ids, v)
		}
	}
	return ids, nil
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
	if v, exists := node["memory_ids"]; exists {
		switch ids := v.(type) {
		case []any:
			return slices.ContainsFunc(ids, func(v any) bool { return memories[text(v)] }), nil
		case string:
			for _, r := range ids {
				if memories[string(r)] {
					return true, nil
				}
			}
		case map[string]any:
			for k := range ids {
				if memories[k] {
					return true, nil
				}
			}
		default:
			return false, review.MalformedProjection()
		}
	}
	return false, nil
}

func (p *projection) prepareRow(s *Store, owner, id string, raw map[string]any) (map[string]any, error) {
	var partErr error
	parts := func(manifest map[string]any) ([]any, error) {
		keys := list(manifest["parts"])
		blobs := make([]any, 0, len(keys))
		for _, key := range keys {
			part, readErr := p.get("conversations", id, "transcript_parts", text(key))
			if readErr != nil {
				partErr = readErr
				return nil, readErr
			}
			blobs = append(blobs, part["blob"])
		}
		return blobs, nil
	}
	row, charged, err := s.prepare(p.tx, owner, id, raw, p.remaining, p.deadline, parts)
	p.remaining -= charged
	if partErr != nil {
		return nil, partErr
	}
	if err != nil {
		return nil, err
	}
	return row, nil
}
