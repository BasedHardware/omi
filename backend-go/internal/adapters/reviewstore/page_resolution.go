package reviewstore

import (
	"errors"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/graphrefs"
)

// PrepareConversation applies the same transcript, speaker and visibility
// rules as the conversation reader in the caller's existing snapshot.
type PrepareConversation func(tx docstore.TenantReadTx, owner, id string, raw map[string]any, remaining int, deadline time.Time, parts func(map[string]any) ([]any, error)) (map[string]any, int, error)

// WithConversation binds the shared row decoder and Review's 1536-document ceiling.
func (s *Store) WithConversation(limit int, duration time.Duration, prepare PrepareConversation) *Store {
	if limit <= 0 {
		limit = 1536
	}
	s.pageLimit = min(limit, 1536)
	s.readTime, s.prepare = duration, prepare
	return s
}

// ErrEntityBudget stops projection. Only an exhausted visibility check is a 503.
var ErrEntityBudget = errors.New("review: entity read budget exhausted")

type projection struct {
	refs         graphrefs.Batch
	tx           docstore.TenantReadTx
	remaining    int
	deadline     time.Time
	now          func() time.Time
	nodes        map[string]map[string]any
	terminals    map[string]review.Entity
	partial      bool
	missing      string
	subtitle     any
	organization string
}

func entityError(status int, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: review.EntityRead, Detail: detail}
}

func (p *projection) many(collection string, ids []string) ([]docstore.Snapshot, error) {
	if p.remaining < len(ids) || p.deadline.Sub(p.now()) <= 50*time.Millisecond {
		return nil, ErrEntityBudget
	}
	p.remaining -= len(ids)
	return p.tx.GetMany(collection, ids)
}

// A rejected batch leaves room for smaller reads on other optional rows.
func (p *projection) skipOversizedBatch(err error) bool {
	if errors.Is(err, ErrEntityBudget) && p.remaining > 0 && p.deadline.Sub(p.now()) > 50*time.Millisecond {
		p.partial = true
		return true
	}
	return false
}

func (p *projection) citationsBatch() *graphrefs.Batch {
	p.refs.Many = p.many
	return &p.refs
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
	if node["node_type"] != "organization" {
		return review.Entity{}, nil
	}
	if live, e := p.citationsBatch().Supported(node); e != nil || !live {
		return review.Entity{}, e
	}
	label, exists := node["label"]
	if !exists {
		label = id
	}
	return namedEntity(id, "organization", label)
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
