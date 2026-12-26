package main

import (
	"cmp"
	"context"
	"math"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Mirror utils/retrieval/token_overlap.py when Pinecone is disabled. Stable
// ordering keeps the newest post and the open task first on relevance ties.
var mcpWord = regexp.MustCompile(`[\pL\pN_]+(?:['.-][\pL\pN_]+)*`)
var mcpStop = strings.Fields("a an and are as at be by for from has have i in is it its me my of on or our so that the this to was we were will with you your")

func mcpTokens(text string) map[string]bool {
	words := map[string]bool{}
	runes := []rune(text)
	for _, w := range mcpWord.FindAllString(cases.Fold().String(string(runes[:min(8000, len(runes))])), -1) {
		if utf8.RuneCountInString(w) > 1 && !slices.Contains(mcpStop, w) {
			words[w] = true
		}
	}
	return words
}

func overlap(q mcpoauth.ReadQuery, rows []mcpRow, key string) []mcpRow {
	terms := mcpTokens(q.Query)
	type match struct {
		row  mcpRow
		hits int
	}
	matches := []match{}
	for _, r := range rows {
		hits := 0
		for w := range mcpTokens(mcpString(r, key)) {
			if terms[w] {
				hits++
			}
		}
		if hits > 0 {
			matches = append(matches, match{r, hits})
		}
	}
	slices.SortStableFunc(matches, func(a, b match) int { return cmp.Compare(b.hits, a.hits) })
	result := []mcpRow{}
	for _, m := range matches[:min(q.Limit, len(matches))] {
		if key == "text" {
			m.row["relevance_score"] = math.RoundToEven(float64(m.hits)/float64(len(terms))*10000) / 10000
		}
		result = append(result, m.row)
	}
	return result
}

func (p *mcpReads) findTasks(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (mcpRow, error) {
	loc, err := time.LoadLocation(q.Zone)
	if err != nil {
		return nil, err
	}
	since := q.Now.Add(-365 * 24 * time.Hour)
	done := true
	rows := []mcpRow{}
	seen := map[string]bool{}
	for _, query := range []actionitemstore.ListQuery{{Limit: 100}, {Limit: 50, Completed: &done}} {
		query.Start = &since
		query.Budget = actionitemstore.Budget{MaxDocuments: 2500, Deadline: q.Now.Add(5 * time.Second)}
		page, e := p.itemStore().MCPList(ctx, c, query)
		if e != nil {
			return nil, e
		}
		if page.Truncated {
			return nil, mcpoauth.ReadError(503, "Task search exceeds the read budget")
		}
		for _, r := range page.Rows {
			if seen[r.ID] || !visibleMCPRow(r.Fields) {
				continue
			}
			seen[r.ID] = true
			item := taskItem(r.ID, r.Fields, loc)
			delete(item, "source_started_at")
			rows = append(rows, item)
		}
	}
	hits := overlap(q, rows, "description")
	if !slices.ContainsFunc(hits, func(hit mcpRow) bool { return hit["conversation_id"] != nil }) {
		return mcpRow{"action_items": hits}, nil
	}
	var visible []mcpRow
	err = p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		visible, e = taskSources(tx, hits, nil)
		return e
	})
	return mcpRow{"action_items": visible}, err
}
