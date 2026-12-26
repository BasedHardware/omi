package memorystore

import (
	"context"
	"fmt"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

// KeywordIndex reads only candidate IDs from the deployed Typesense collection.
type KeywordIndex struct {
	Client *httpx.Client
	Key    string
}

type keywordResults struct {
	Results []struct {
		Hits []struct {
			Document struct {
				Owner    string `json:"userId"`
				ID       string `json:"memory_id"`
				LegacyID string `json:"id"`
			} `json:"document"`
		} `json:"hits"`
		Error string `json:"error"`
	} `json:"results"`
}

func (k KeywordIndex) ids(ctx context.Context, uid, query string, limit int) ([]string, error) {
	unavailable := mcpoauth.ReadError(503, "Memory search is temporarily unavailable.")
	if k.Client == nil || k.Key == "" {
		return nil, unavailable
	}
	quoted := strings.NewReplacer("\\", "\\\\", "`", "\\`").Replace(uid)
	search := productRow{"collection": "canonical_memory_atoms", "q": query, "query_by": "content,entity_terms,predicate",
		"filter_by": "userId:=`" + quoted + "` && layer:=long_term && status:=active && schema_version:=1",
		"sort_by":   "created_at:desc", "per_page": limit, "page": 1, "include_fields": "userId,memory_id,id"}
	return k.candidates(ctx, uid, search, limit)
}

func (k KeywordIndex) candidates(ctx context.Context, uid string, search productRow, limit int) ([]string, error) {
	unavailable := mcpoauth.ReadError(503, "Search is temporarily unavailable.")
	var out keywordResults
	fault := k.Client.Do(ctx, httpx.Request{Method: "POST", Path: "/multi_search", Header: map[string]string{"X-TYPESENSE-API-KEY": k.Key},
		Body: productRow{"searches": []productRow{search}}, Out: &out})
	if fault != nil || len(out.Results) != 1 || out.Results[0].Error != "" || out.Results[0].Hits == nil {
		return nil, unavailable
	}
	ids := []string{}
	for _, hit := range out.Results[0].Hits {
		id := hit.Document.ID
		if id == "" {
			id = hit.Document.LegacyID
		}
		if hit.Document.Owner == uid && mcpoauth.ValidID(id) && !slices.Contains(ids, id) {
			ids = append(ids, id)
		}
		if len(ids) >= limit {
			break
		}
	}
	return ids, nil
}

var word = regexp.MustCompile(`[\p{L}\p{N}]+`)

func queryWords(s string) map[string]bool {
	out := map[string]bool{}
	for _, w := range word.FindAllString(strings.ToLower(s), -1) {
		if utf8.RuneCountInString(w) >= 3 {
			out[w] = true
		}
	}
	return out
}
func exactMatch(terms map[string]bool, text string) bool {
	keys := queryWords(text)
	for term := range terms {
		if !keys[term] {
			return false
		}
	}
	return len(terms) > 0
}

// MCPSearch follows the Pinecone-off path. The recent-word scan also covers
// commits that have not reached Typesense. Never use index text as authority.
func (s *Store) MCPSearch(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery, index KeywordIndex) (map[string]any, error) {
	uid := c.Tenant()
	var profile struct {
		Protection string `firestore:"data_protection_level"`
	}
	_, err := s.docs.ReadTenantRoot(ctx, c, []string{"data_protection_level"}, &profile)
	if err != nil {
		return nil, err
	}
	var ids []string
	candidateLimit := min(3*q.Limit, 20)
	if profile.Protection != "e2ee" {
		ids, err = index.ids(ctx, uid, strings.TrimSpace(q.Query), candidateLimit*3)
		if err != nil {
			return nil, err
		}
	}
	words := queryWords(q.Query)
	rows := []productRow{}
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		candidates, loaded, e := recentMCP(tx, ids, words, candidateLimit)
		if e != nil {
			return e
		}
		rows, e = hydrateMCP(tx, uid, candidates, loaded, q)
		return e
	})
	if err != nil {
		return nil, err
	}
	out := productRow{"memories": rows, "effective_limit": q.Limit, "search_coverage": "eligible_indexed_memories"}
	if len(rows) == 0 {
		out["message"] = "No eligible indexed matches. This does not establish absence; use the memory list."
	}
	return out, nil
}

func recentMCP(tx docstore.TenantReadTx, ids []string, words map[string]bool, candidateLimit int) ([]string, map[string]productRow, error) {
	candidates := append([]string{}, ids...)
	loaded := map[string]productRow{}
	if len(words) > 0 {
		recent, e := mcpWindow(tx, 100)
		if e != nil {
			return nil, nil, e
		}
		for _, r := range recent {
			id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
			loaded[id] = r.Fields
			if exactMatch(words, fields(r.Fields).text("content")) && len(candidates) < len(ids)+candidateLimit {
				candidates = append(candidates, id)
			}
		}
	}

	return candidates, loaded, nil
}

func (read *memoryRead) loadMCPBatch(tx docstore.TenantReadTx, ids []string, loaded map[string]productRow) error {
	var missing []string
	for _, id := range ids {
		if _, ok := loaded[id]; !ok {
			missing = append(missing, id)
		}
	}
	if err := read.charge(len(missing)); err != nil {
		return err
	}
	docs, err := tx.GetMany("memory_items", missing)
	if err != nil {
		return err
	}
	for i, doc := range docs {
		loaded[missing[i]] = doc.Fields
	}
	return nil
}

func hydrateMCP(tx docstore.TenantReadTx, uid string, candidates []string, loaded map[string]productRow, q mcpoauth.ReadQuery) ([]productRow, error) {
	read := newMemoryRead()
	read.budget -= len(loaded)
	if loaded == nil {
		loaded = map[string]productRow{}
	}
	seen := map[string]bool{}
	rows := []productRow{}
	for batch := range slices.Chunk(candidates, q.Limit) {
		if err := read.loadMCPBatch(tx, batch, loaded); err != nil {
			return nil, err
		}
		var projected []mcpProjection
		for _, id := range batch {
			if seen[id] {
				continue
			}
			seen[id] = true
			raw := loaded[id]
			if item, ok := mcpMemory(uid, id, raw, q); ok {
				projected = append(projected, mcpProjection{source: sourceRow{raw: raw}, item: item})
			}
		}
		visible, err := read.visible(tx, projected)
		if err != nil {
			return nil, err
		}
		for _, v := range visible {
			row := v.item
			rows = append(rows, productRow{"id": row["id"], "content": row["content"], "category": row["category"], "relevance_score": 0.0,
				"source_at": row["source_at"], "extracted_at": row["extracted_at"], "capture_confidence": row["capture_confidence"], "veracity": row["veracity"]})
			if len(rows) >= q.Limit {
				return rows, nil
			}
		}
	}
	return rows, nil
}

// ConversationIDs restricts the index response to owner and document id.
// The returned ids have no authority until hydrated from the owner snapshot.
func (k KeywordIndex) ConversationIDs(ctx context.Context, uid string, q mcpoauth.ReadQuery) ([]string, error) {
	if k.Client == nil || k.Key == "" {
		return nil, mcpoauth.ReadError(503, "Search is temporarily unavailable.")
	}
	quoted := strings.NewReplacer("\\", "\\\\", "`", "\\`").Replace(uid)
	filter := "userId:=`" + quoted + "` && discarded:=false"
	if q.Start != nil {
		filter += fmt.Sprintf(" && created_at:>=%d", q.Start.Unix())
	}
	if q.End != nil {
		filter += fmt.Sprintf(" && created_at:<=%d", q.End.Unix())
	}
	return k.candidates(ctx, uid, productRow{"collection": "conversations", "q": q.Query, "query_by": "structured.overview, structured.title", "filter_by": filter, "sort_by": "created_at:desc", "per_page": q.Limit, "page": 1, "include_fields": "userId,id"}, q.Limit)
}
