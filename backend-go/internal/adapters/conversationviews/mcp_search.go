package conversationviews

import (
	"context"
	"errors"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errDeferredSpeech = errors.New("transcript search deferred")

// MCPLiteral reads transcript text only from the caller's snapshot. Reserve
// half of the 50 document budget for marker reads and charge part reads too.
func (s *Store) MCPLiteral(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	uid := c.Tenant()
	var result mcpDoc
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		if q.ID != "" {
			row, card, e := s.readMCPDetail(tx, uid, q, budget)
			if errors.Is(e, errDeferredSpeech) {
				result = literalEnvelope([]mcpDoc{}, 1, 0, true)
				return nil
			}
			if e != nil {
				return e
			}
			segments, e := s.mcpSegments(uid, row)
			if e != nil {
				return e
			}
			matches := []mcpDoc{}
			if match := literalMatch(card, segments, q.Query); match != nil {
				matches = append(matches, match)
			}
			result = literalEnvelope(matches, 1, 0, true)
			return nil
		}
		budget.MaxDocuments = 50
		budget.ReadDeadline = budget.clk.Now().Add(4 * time.Second)
		var e error
		result, e = s.scanSpeech(tx, uid, q, budget)
		return e
	})
	if errors.Is(err, ErrMissing) {
		return nil, mcpoauth.ReadError(404, "Conversation not found.")
	}
	if errors.Is(err, ErrLocked) {
		return nil, mcpoauth.ReadError(402, "A paid plan is required to access this conversation.")
	}
	return result, err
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

func (s *Store) searchPage(q mcpoauth.ReadQuery, uid string) (docstore.GroupScan, string, error) {
	args := readmodel.ScopeDict{"surface": "transcript-search-v1", "uid": uid, "query": q.Query, "start": nil, "end": nil}
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields(mcpDetailMask), Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true, Limit: 25}
	if q.Start != nil {
		args["start"] = *q.Start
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

func (s *Store) scanSpeech(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, b *viewBudget) (mcpDoc, error) {
	scan, scope, err := s.searchPage(q, uid)
	if err != nil {
		return nil, err
	}
	page := speechPage{matches: []mcpDoc{}}
	limit := scan.Limit
	for page.examined < limit {
		// As in transcript_search.py, give the first row the full allowance.
		// Later batches commit only after every row and marker fits.
		scan.Limit = min(4, limit-page.examined, (b.MaxDocuments-b.Charged)/2)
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
		next, err := s.speechBatch(tx, uid, q, b, rows, page)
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

func (s *Store) speechBatch(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, b *viewBudget, rows []docstore.ScanRow, page speechPage) (speechPage, error) {
	if err := b.charge(2 * len(rows)); err != nil || len(rows) == 0 {
		return page, err
	}
	ids, markers, err := speechMarkers(tx, rows)
	if err != nil {
		return page, err
	}
	for i, r := range rows {
		if len(page.matches) >= q.Limit {
			break
		}
		q.ID = ids[i]
		pos := readmodel.Position{ID: q.ID, CreatedAt: mcpValue[time.Time](r.Fields["created_at"])}
		if !markers[i].Exists && speechVisible(r, q) {
			match, through, err := s.rowMatch(tx, uid, q, r, b)
			switch {
			case errors.Is(err, crypt.ErrUnreadable), errors.Is(err, storedcodec.ErrUndecodable):
				page.unreadable++
			case err != nil:
				return page, err
			default:
				if !page.add(match, through) {
					return page, nil
				}
			}
		}
		page.last = pos
		page.examined++
	}
	return page, b.charge(0)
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

func (s *Store) rowMatch(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, b *viewBudget) (mcpDoc, string, error) {
	row, card, err := s.prepareMCPDetail(tx, uid, q, r, b)
	if err != nil {
		return nil, "", err
	}
	segments, err := s.mcpSegments(uid, row)
	if err != nil {
		return nil, "", err
	}
	return literalMatch(card, segments, q.Query), mcpValue[string](card["created_at"]), nil
}

func literalMatch(card mcpDoc, segs []mcpDoc, query string) mcpDoc {
	hits, more := mcpSnippets(segs, query, 400)
	if len(hits) == 0 {
		return nil
	}
	summary := mcpValue[mcpDoc](card["structured"])
	return mcpDoc{"conversation": mcpDoc{"id": card["id"], "title": summary["title"], "created_at": card["created_at"], "started_at": card["started_at"], "finished_at": card["finished_at"]}, "hits": hits, "more_hits": more}
}

var speechWords = regexp.MustCompile(`[\pL\pN]+`)

func foldSpeech(text string) string {
	return cases.Fold().String(norm.NFKC.String(text))
}

// Prefer the phrase. Otherwise every term must occur in this one segment,
// with single-character terms matching only whole words ("plan B").
func speechCenter(text, phrase string, terms []string) (int, bool) {
	if before, _, ok := strings.Cut(text, phrase); ok {
		return utf8.RuneCountInString(before) + utf8.RuneCountInString(phrase)/2, true
	}
	start, end := len(text), 0
	var words []string
	for _, term := range terms {
		if utf8.RuneCountInString(term) == 1 {
			if words == nil {
				words = speechWords.FindAllString(text, -1)
			}
			if !slices.Contains(words, term) {
				return 0, false
			}
			continue
		}
		i := strings.Index(text, term)
		if i < 0 {
			return 0, false
		}
		start = min(start, i)
		end = max(end, i+len(term))
	}
	if end == 0 {
		return 0, false
	}
	return (utf8.RuneCountInString(text[:start]) + utf8.RuneCountInString(text[:end])) / 2, true
}

func mcpSnippets(segs []mcpDoc, query string, width int) ([]mcpDoc, bool) {
	hits := []mcpDoc{}
	speakers := mcpSpeakers(segs, nil, false)
	needle := foldSpeech(query)
	terms := speechWords.FindAllString(needle, -1)
	for i, seg := range segs {
		text := strings.Join(strings.Fields(mcpValue[string](seg["text"])), " ")
		center, found := speechCenter(foldSpeech(text), needle, terms)
		if !found {
			continue
		}
		if len(hits) == 5 {
			return hits, true
		}
		runes := []rune(text)
		start := max(0, center-width/2)
		start = min(start, max(0, len(runes)-width))
		hit := mcpDoc{"text": string(runes[start:min(len(runes), start+width)]), "segment_index": i, "speaker_key": speakers[i].key, "speaker_label": speakers[i].label}
		if id, ok := seg["id"].(string); ok {
			hit["segment_id"] = id
		}
		for _, k := range []string{"start", "end"} {
			if n, ok := mcpSeconds(seg[k]); ok {
				hit[k] = max(0, n)
			}
		}
		hits = append(hits, hit)
	}
	return hits, false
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

func speechVisible(r docstore.ScanRow, q mcpoauth.ReadQuery) bool {
	return r.Fields["status"] == "completed" && r.Fields["discarded"] == false && listedMCP(r, q) && r.Fields["is_locked"] != true && r.Fields["processing_deferred"] != true
}

func speechMarkers(tx docstore.TenantReadTx, rows []docstore.ScanRow) ([]string, []docstore.Snapshot, error) {
	ids := make([]string, len(rows))
	for i, r := range rows {
		ids[i] = mcpValue[string](mcpPosition(r)["id"])
	}
	markers, err := tx.GetMany("deleted_conversations", ids)
	return ids, markers, err
}
