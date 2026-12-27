package reviewstore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PageHistory binds the client and caches the plan check for this page only.
type PageHistory func(docstore.TenantReadTx, string, string, string, string) func(map[string]any) bool

type page struct {
	hides      func(map[string]any) bool
	uid        string
	target     review.Entity
	identities []string
	body       map[string]any
	cache      map[string]map[string]any
	withheld   map[string]bool
	recent     map[string]bool
	questions  []map[string]any
	dream      *bool
}

// EntityPage preserves a partial page after resolution, including the offer
// transaction when the later graph scan exhausts its budget.
func (s *Store) EntityPage(ctx context.Context, c apix.Call, id, platform, version string) (map[string]any, bool, error) {
	ctx, cancel := context.WithTimeout(ctx, s.readTime)
	defer cancel()
	deadline := s.clock.Now().Add(s.readTime)
	uid := c.Tenant()
	var body map[string]any
	var edgeErr error
	var payload string
	if s.HistoryPayload != nil {
		if value, on := s.HistoryPayload(ctx, c); on {
			payload = value
		}
	}
	err := s.docs.Fenced(ctx, c, uid, func(write *docstore.Tx) error {
		tx := write.TenantReader(ctx)
		result := page{uid: uid, cache: map[string]map[string]any{}, withheld: map[string]bool{}, recent: map[string]bool{}}
		body, edgeErr = nil, nil
		if s.PageHistory != nil && payload != "" {
			result.hides = s.PageHistory(tx, uid, platform, version, payload)
		}
		p := projection{tx: tx, remaining: s.pageLimit, deadline: deadline, now: s.clock.Now, nodes: map[string]map[string]any{}, terminals: map[string]review.Entity{}}
		loadErr := result.load(s, &p, id)
		body = result.body
		if loadErr != nil {
			return loadErr
		}
		for _, row := range result.questions {
			offer, e := result.offer(s, &p, row)
			if e != nil {
				return e
			}
			if offer.data != nil {
				body["pending_question"] = offer.item
				// Firestore requires reads before writes. Preserve the offer
				// even if the final edge scan produces only a partial page.
				edgeErr = result.edges(&p)
				return write.Set(offer.ref, offer.data)
			}
		}
		return result.edges(&p)
	})
	if err == nil {
		err = edgeErr
	}
	return pageResult(body, err)
}

func pageResult(body map[string]any, err error) (map[string]any, bool, error) {
	if errors.Is(err, ErrEntityBudget) || errors.Is(err, context.DeadlineExceeded) {
		if body == nil {
			e := entityError(503, "entity_read_budget_exhausted")
			e.Header = map[string]string{"X-Omi-List-Truncated": "true"}
			return nil, false, e
		}
		return body, true, nil
	}
	return body, false, err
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
	if !optionalText(p.subtitle) {
		return review.MalformedProjection()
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
