package reviewstore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type page struct {
	uid        string
	target     review.Entity
	identities []string
	body       map[string]any
	cache      map[string]map[string]any
	withheld   map[string]bool
	recent     map[string]bool
	questions  []map[string]any
}

// EntityPage preserves a partial page after resolution, including the offer
// transaction when the later graph scan exhausts its budget.
func (s *Store) EntityPage(ctx context.Context, c apix.Call, id string) (map[string]any, bool, error) {
	ctx, cancel := context.WithTimeout(ctx, s.readTime)
	defer cancel()
	deadline := s.clock.Now().Add(s.readTime)
	uid := c.Tenant()
	var result page
	var nodes map[string]map[string]any
	var terminals map[string]review.Entity
	var remaining int
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		result = page{uid: uid, cache: map[string]map[string]any{}, withheld: map[string]bool{}, recent: map[string]bool{}}
		nodes, terminals = map[string]map[string]any{}, map[string]review.Entity{}
		p := projection{tx: tx, remaining: s.pageLimit, deadline: deadline, now: s.clock.Now, nodes: nodes, terminals: terminals}
		err := result.load(s, &p, id)
		remaining = p.remaining
		return err
	})
	if err == nil {
		for _, row := range result.questions {
			offered, writeErr := result.offer(ctx, c, s, row)
			if writeErr != nil {
				return nil, false, writeErr
			}
			if offered {
				result.body["pending_question"] = row["item"]
				break
			}
		}
		err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			p := projection{tx: tx, remaining: remaining, deadline: deadline, now: s.clock.Now, nodes: nodes, terminals: terminals}
			return result.edges(&p)
		})
	}
	if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
		if result.body == nil {
			e := entityError(503, "entity_read_budget_exhausted")
			e.Header = map[string]string{"X-Omi-List-Truncated": "true"}
			return nil, false, e
		}
		return result.body, true, nil
	}
	return result.body, false, err
}

func (a *page) load(s *Store, p *projection, id string) error {
	ref, err := p.resolve(id)
	if err != nil {
		return err
	}
	if ref.ID == "" {
		return entityError(404, p.missing)
	}
	a.target = ref
	node := p.nodes[ref.ID]
	a.identities = []string{ref.ID}
	for _, v := range list(node["merged_entity_ids"]) {
		if len(a.identities) == 10 {
			break
		}
		a.identities = append(a.identities, text(v))
	}
	a.body = map[string]any{"entity_id": ref.ID, "name": ref.Name, "type": ref.Type, "subtitle": p.subtitle, "organization": nil, "summary": nil, "summary_updated_at": nil, "pending_question": nil}
	for _, field := range []string{"facts", "decisions", "people", "projects", "recent_conversations", "open_tasks"} {
		a.body[field] = []any{}
	}
	if ref.Type != "organization" && p.organization != "" {
		org, e := p.resolve(p.organization)
		if e != nil {
			return e
		}
		if org.ID != "" {
			a.body["organization"] = org
		}
	}
	cached, err := p.get("entity_pages", ref.ID)
	if err != nil {
		return err
	}
	cached, err = (&ChangesStore{codec: s.codec}).decodeJournal(a.uid, cached)
	if err != nil {
		return err
	}
	if _, ok := cached["summary"].(string); !ok && cached["summary"] != nil {
		return review.MalformedProjection()
	}
	a.body["summary"] = cached["summary"]
	if raw := cached["updated_at"]; raw != nil {
		stamp, ok := wireDate(raw, false)
		if !ok {
			return review.MalformedProjection()
		}
		a.body["summary_updated_at"] = stamp
	}
	return a.linked(s, p, node)
}

func (a *page) linked(s *Store, p *projection, node map[string]any) error {
	if err := a.conversations(s, p); err != nil {
		return err
	}
	if err := a.facts(s, p); err != nil {
		return err
	}
	for i, v := range list(node["conversation_ids"]) {
		if i == 30 {
			break
		}
		if docstore.StorableID(text(v)) {
			a.recent[text(v)] = true
		}
	}
	if a.target.Type == "project" {
		if err := a.tasks(p); err != nil {
			return err
		}
	}
	return a.finish(s, p)
}

func (a *page) finish(s *Store, p *projection) error {
	for key, row := range a.cache {
		ids, e := associatedIDs(row)
		if e != nil {
			return e
		}
		for _, value := range ids {
			if slices.Contains(a.identities, text(value)) {
				a.recent[key] = true
				break
			}
		}
	}
	if err := a.recentConversations(s, p); err != nil {
		return err
	}
	return a.proposals(s, p)
}

func (a *page) edges(p *projection) error {
	limit := min(1001, max(1, p.remaining*3/4))
	rows, err := p.scan(docstore.Stream{Collection: "knowledge_edges", Fields: []string{"source_id", "target_id"}, Limit: limit})
	if err != nil {
		return err
	}
	seen := map[string]bool{}
	people, projects := []review.Entity{}, []review.Entity{}
	for _, row := range rows[:min(1000, len(rows))] {
		source, target := text(row.Fields["source_id"]), text(row.Fields["target_id"])
		if !slices.Contains(a.identities, source) {
			source, target = target, source
		}
		if !slices.Contains(a.identities, source) || target == "" || seen[target] || slices.Contains(a.identities, target) {
			continue
		}
		ref, e := p.resolve(target)
		if e != nil {
			err = e
			break
		}
		if ref.ID == "" || slices.Contains(a.identities, ref.ID) || seen[ref.ID] {
			continue
		}
		seen[ref.ID] = true
		switch ref.Type {
		case "person":
			people = append(people, ref)
		case "project":
			projects = append(projects, ref)
		case "organization":
			if a.target.Type != "organization" && a.body["organization"] == nil {
				a.body["organization"] = ref
			}
		}
	}
	a.body["people"], a.body["projects"] = people[:min(30, len(people))], projects[:min(30, len(projects))]
	if err == nil && p.partial {
		return ErrEntityBudget
	}
	return err
}
