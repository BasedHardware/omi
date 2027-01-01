package conversationviews

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errDeferredSpeech = errors.New("transcript search deferred")

// MCPLiteral reads transcript text only from the caller's snapshot. Allow
// a total of 50 documents for rows, parts, markers and source checks.
func (s *Store) MCPLiteral(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	uid := c.Tenant()
	var history *historyRule
	if q.ID == "" && s.speechHistory != nil {
		if payload, on := s.speechHistory(ctx, c); on {
			history = parseHistory(payload, "", "")
		}
	}
	var result mcpDoc
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		if q.ID != "" {
			result, e = s.scopedSpeech(tx, uid, q, budget)
			return e
		}
		budget.Charged = 0
		budget.MaxDocuments = 50
		budget.ReadDeadline = budget.clk.Now().Add(4 * time.Second)
		var cutoff *time.Time
		if historyApplies(tx, history, q.Now) {
			cutoff = new(q.Now.UTC().AddDate(0, 0, -history.Days))
		}
		result, e = s.scanSpeech(ctx, tx, uid, q, budget, cutoff)
		if e == nil && cutoff != nil {
			note := "[Conversations from before " + cutoff.Format(time.DateOnly) + " are hidden on the free plan and were not searched. Do not say they do not exist; the user can upgrade their plan to access them.]"
			result["warning"] = strings.TrimSpace(mcpValue[string](result["warning"]) + " " + note)
		}
		return e
	})
	if errors.Is(err, ErrMissing) || errors.Is(err, disclosure.ErrPairingUnknown) {
		return nil, mcpoauth.ReadError(404, "Conversation not found. Use the full id from get_conversations or search results.")
	}
	if errors.Is(err, ErrLocked) {
		return nil, mcpoauth.ReadError(402, "A paid plan is required to access this conversation.")
	}
	return result, err
}

func (s *Store) scopedSpeech(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, budget *viewBudget) (mcpDoc, error) {
	row, card, err := s.readMCPDetail(tx, uid, q, budget)
	if errors.Is(err, docstore.ErrDeletionsUnread) || errors.Is(err, disclosure.ErrUnread) || errors.Is(err, readmodel.ErrBudgetExhausted) {
		retry := mcpoauth.ReadError(503, "Transcript search unavailable. Retry shortly.")
		retry.Header = map[string]string{"Retry-After": "2"}
		return nil, retry
	}
	if errors.Is(err, errDeferredSpeech) {
		return literalEnvelope([]mcpDoc{}, 1, 0, true), nil
	}
	if err != nil {
		return nil, err
	}
	segments, err := s.mcpSegments(uid, row)
	if err != nil {
		return nil, err
	}
	matches := []mcpDoc{}
	if match := literalMatch(card, segments, q.Query); match != nil {
		matches = append(matches, match)
	}
	return literalEnvelope(matches, 1, 0, true), nil
}

func literalEnvelope(matches []mcpDoc, examined, unreadable int, complete bool) mcpDoc {
	coverage := "literal_transcript_scan"
	if !complete || unreadable > 0 {
		coverage += "_partial"
	}
	return mcpDoc{"matches": matches, "examined": examined, "unreadable": unreadable, "complete": complete, "next_cursor": nil, "search_coverage": coverage}
}

// WithMCPSearchCursor uses the same signed bookmark as Python transcript_search.
func (s *Store) WithMCPSearchCursor(key string, ttl time.Duration) *Store {
	s.speechCursor = pagecursor.New([]byte(key), ttl)
	return s
}

// WithMCPSearchHistory binds account searches to the existing free-history rule.
func (s *Store) WithMCPSearchHistory(rule func(context.Context, apix.Call) (string, bool)) *Store {
	s.speechHistory = rule
	return s
}

func (s *Store) searchPage(q mcpoauth.ReadQuery, uid string, cutoff *time.Time) (docstore.GroupScan, string, error) {
	args := readmodel.ScopeDict{"surface": "transcript-search-v1", "uid": uid, "query": q.Query, "start": nil, "end": nil}
	scan := docstore.GroupScan{Collection: "conversations", FullDocument: true, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true, Limit: 25}
	if q.Start != nil {
		args["start"] = *q.Start
	}
	// The moving floor is not part of the signed query.
	if cutoff != nil && (q.Start == nil || q.Start.Before(*cutoff)) {
		q.Start = cutoff
	}
	if q.Start != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: ">=", Value: *q.Start})
	}
	if q.End != nil {
		args["end"] = *q.End
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: "<=", Value: *q.End})
	}
	scope := pagecursor.Scope(args)
	if q.Cursor != "" {
		pos, err := s.speechCursor.Decode(q.Cursor, scope, q.Now)
		if err != nil || !mcpoauth.ValidID(pos.ID) {
			return scan, "", mcpoauth.ReadError(400, "Invalid or expired transcript cursor")
		}
		scan.After, scan.AfterPath = []any{pos.CreatedAt}, "users/"+uid+"/conversations/"+pos.ID
	}
	return scan, scope, nil
}

func (s *Store) scanSpeech(ctx context.Context, tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, b *viewBudget, cutoff *time.Time) (mcpDoc, error) {
	scan, scope, err := s.searchPage(q, uid, cutoff)
	if err != nil {
		return nil, err
	}
	reader, err := s.newSpeechScan(tx, uid, b, q.Zone)
	if err != nil {
		return nil, err
	}
	page := speechPage{matches: []mcpDoc{}}
	limit := scan.Limit
	for page.examined < limit {
		// As in transcript_search.py, give the first row the full allowance.
		// Later batches commit only after every row and marker fits.
		scan.Limit = min(4, limit-page.examined, b.MaxDocuments-b.Charged)
		if scan.Limit == 0 || b.charge(0) != nil {
			break
		}
		if page.examined == 0 {
			scan.Limit = 1
		}
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		next, err := s.speechBatch(ctx, reader, q, rows, page)
		if errors.Is(err, readmodel.ErrBudgetExhausted) {
			break
		}
		if err != nil {
			return nil, err
		}
		if next.examined < page.examined+len(rows) {
			page = next
			break
		}
		page = next
		if len(rows) < scan.Limit {
			return literalEnvelope(page.matches, page.examined, page.unreadable, true), nil
		}
		scan.After, scan.AfterPath = []any{page.last.CreatedAt}, rows[len(rows)-1].Path
	}
	return s.partialSpeech(q.Now, page, scope)
}

type speechPage struct {
	matches              []mcpDoc
	examined, unreadable int
	last                 readmodel.Position
	through              *string
}

type speechCandidate struct {
	row        readmodel.Row
	unreadable bool
}

func (s *Store) speechBatch(ctx context.Context, scan *speechScan, q mcpoauth.ReadQuery, rows []docstore.ScanRow, page speechPage) (speechPage, error) {
	if err := scan.budget.charge(len(rows)); err != nil || len(rows) == 0 {
		return page, err
	}
	prepared := make([]speechCandidate, len(rows))
	var ids []string
	for i, r := range rows {
		visible, err := speechVisible(r.Fields, q.Now)
		if err != nil {
			return page, err
		}
		if !visible {
			continue
		}
		id := mcpValue[string](mcpPosition(r)["id"])
		row, err := s.searchRow(ctx, scan, id, r.Fields, q.Now)
		if errors.Is(err, errSpeechRow) {
			prepared[i].unreadable = true
			continue
		}
		if err != nil {
			return page, err
		}
		prepared[i].row = row
		ids = append(ids, id)
	}
	if err := scan.markers.load(ids, scan.budget, scan.tx.DeletedConversations); err != nil {
		return page, err
	}
	if err := scan.collect(q, rows, prepared, &page); err != nil {
		return page, err
	}
	return page, scan.budget.charge(0)
}

// Project the entire batch before advancing. A source lookup over budget
// rolls back the whole batch, even when an early row would fill the page.
func (scan *speechScan) projectBatch(prepared []speechCandidate, now time.Time) error {
	cards := disclosure.OwnerPage(scan.speechReader, scan.owner)
	var rows []readmodel.Row
	for _, candidate := range prepared {
		if candidate.row != nil {
			rows = append(rows, candidate.row)
		}
	}
	if err := cards.PrepareMixed(rows); err != nil {
		return err
	}
	for i, candidate := range prepared {
		if candidate.row == nil {
			continue
		}
		card, err := scan.project(cards, candidate.row, now)
		switch {
		case errors.Is(err, docstore.ErrDeletionsUnread):
			prepared[i] = speechCandidate{unreadable: true}
		case errors.Is(err, disclosure.ErrHidden), errors.Is(err, disclosure.ErrPairingUnknown):
			prepared[i] = speechCandidate{}
		case err != nil:
			return err
		default:
			prepared[i].row = card
		}
	}
	return nil
}

// Count only the rows before the cursor, even if we prepared a larger batch.
func (scan *speechScan) collect(q mcpoauth.ReadQuery, rows []docstore.ScanRow, prepared []speechCandidate, page *speechPage) error {
	if err := scan.projectBatch(prepared, q.Now); err != nil {
		return err
	}
	for i, r := range rows {
		if len(page.matches) >= q.Limit {
			break
		}
		candidate := prepared[i]
		if candidate.unreadable {
			page.unreadable++
		} else if candidate.row != nil {
			match, through, err := scan.match(candidate.row, q)
			if err != nil {
				page.unreadable++
			} else if !page.add(match, through) {
				break
			}
		}
		page.last = readmodel.Position{ID: mcpValue[string](mcpPosition(r)["id"]), CreatedAt: mcpValue[time.Time](r.Fields["created_at"])}
		page.examined++
	}
	return nil
}

func (page *speechPage) add(match mcpDoc, through string) bool {
	if match != nil {
		if len(page.matches) > 0 && mcpSize(page.matches)+mcpSize(match) > 52000 {
			return false
		}
		page.matches = append(page.matches, match)
	}
	page.through = &through
	return true
}

func (s *Store) partialSpeech(now time.Time, page speechPage, scope string) (mcpDoc, error) {
	if page.examined == 0 {
		return nil, mcpoauth.ReadError(503, "Transcript search made no progress before its deadline. Retry or narrow the dates.")
	}
	result := literalEnvelope(page.matches, page.examined, page.unreadable, false)
	token, err := s.speechCursor.Encode(page.last, scope, now)
	if err != nil {
		return nil, mcpoauth.ReadError(503, "Transcript paging unavailable.")
	}
	result["next_cursor"] = token
	result["scanned_through"] = page.through
	if len(page.matches) == 0 {
		result["warning"] = "No match in the conversations scanned so far, which stop at scanned_through. Older conversations were not searched: continue with next_cursor before concluding the words were never said."
	}
	return result, nil
}

// MCPKeywordCards accepts candidate identities only. Read every card and
// snippet from the owner snapshot, excluding moved or deleted index hits.
func (s *Store) MCPKeywordCards(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery, ids []string) (map[string]any, error) {
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	uid := c.Tenant()
	var result mcpDoc
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, err := mcpByIDs(tx, uid, ids)
		if err != nil {
			return err
		}
		cards := []mcpDoc{}
		remaining := 53000
		for _, id := range ids {
			r, ok := rows[id]
			if !ok || !searchable(r, q) {
				continue
			}
			q.ID = id
			card, e := s.keywordCard(tx, uid, q, r, budget)
			if errors.Is(e, ErrMissing) {
				continue
			}
			if e != nil {
				return e
			}
			remaining -= mcpSize(card)
			if remaining < 0 {
				break
			}
			cards = append(cards, card)
		}
		result = mcpDoc{"conversations": cards, "search_coverage": "keyword_only", "unavailable_indexes": []string{"summary_vectors"}}
		if len(cards) == 0 {
			result["message"] = "No indexed matches. Try search_transcripts for words spoken in a conversation."
		}
		return nil
	})
	return result, err
}

func searchable(r docstore.ScanRow, q mcpoauth.ReadQuery) bool {
	t, ok := r.Fields["created_at"].(time.Time)
	return ok && listedMCP(r, q) && r.Fields["status"] == "completed" && r.Fields["processing_deferred"] != true && r.Fields["is_locked"] != true && (q.Start == nil || !t.Before(*q.Start)) && (q.End == nil || !t.After(*q.End))
}

func (s *Store) keywordCard(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, budget *viewBudget) (mcpDoc, error) {
	row, card, err := s.prepareMCPDetail(tx, uid, q, r, budget)
	if err != nil {
		return nil, err
	}
	segments, err := s.mcpSegments(uid, row)
	if err != nil {
		return nil, err
	}
	hits, _ := mcpSnippets(segments, q.Query, 240)
	card["match_snippets"] = hits
	basis := []string{"keyword"}
	if len(hits) > 0 {
		basis = append(basis, "transcript")
	}
	card["match_basis"] = basis
	selected, err := selectMCPFields(card, q.Fields)
	if err != nil {
		return nil, err
	}
	selected["match_basis"] = basis
	return selected, nil
}
