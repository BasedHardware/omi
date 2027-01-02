package conversationviews

import (
	"context"
	"errors"
	"path"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Share the snapshot, source cache and document allowance across refills.
type mcpList struct {
	speechReader
	store      *Store
	uid        string
	cards      *disclosure.Cards
	speech     *storedDetail
	unreadable bool
}

// newMCPList bounds an MCP page to 500 documents.
func (s *Store) newMCPList(tx docstore.TenantReadTx, uid string, b *viewBudget) *mcpList {
	b.MaxDocuments = min(b.MaxDocuments, 500)
	return s.newCardList(tx, uid, b)
}

func (s *Store) newCardList(tx docstore.TenantReadTx, uid string, b *viewBudget) *mcpList {
	reader := speechReader{tx, b, pageMarkers{}}
	return &mcpList{speechReader: reader, store: s, uid: uid, cards: disclosure.OwnerPage(reader, uid)}
}

func (s *Store) finishMCPList(unreadable int, err error) error {
	if err == nil && unreadable > 0 && s.CountUnreadableMCP != nil {
		s.CountUnreadableMCP(float64(unreadable))
	}
	call, isCall := errors.AsType[*docstore.CallError](err)
	if errors.Is(err, readmodel.ErrBudgetExhausted) || errors.Is(err, disclosure.ErrUnread) || errors.Is(err, docstore.ErrDeletionsUnread) ||
		errors.Is(err, context.DeadlineExceeded) || isCall && call.Kind == docstore.KindTransient {
		return mcpoauth.ReadError(503, "Conversation list temporarily unavailable. Retry shortly.")
	}
	return err
}

// Commit a row only after its source checks and any requested transcript
// fit. Both orders can then resume immediately before an unfinished row.
type mcpPage struct {
	cards                       []mcpDoc
	last                        docstore.ScanRow
	skip, remaining, unreadable int
	pending                     []string
	ingest                      *ingestPosition
	more, sizeLimited           bool
}

func (p *mcpPage) result(q mcpoauth.ReadQuery) mcpDoc {
	out := mcpDoc{"conversations": p.cards, "has_more": p.more, "effective_limit": q.Limit, "timezone": q.Zone}
	if p.sizeLimited {
		out["effective_limit"], out["truncated_by"] = len(p.cards), "response_budget"
	}
	return out
}

func (l *mcpList) page(scan docstore.GroupScan, q mcpoauth.ReadQuery, pos *ingestPosition) (mcpPage, error) {
	p := mcpPage{cards: []mcpDoc{}, skip: q.Offset, remaining: 55000, ingest: pos}
	for left := 250; left > 0; {
		// Give the first row the entire allowance. On refills reserve a
		// marker per candidate and ask for at most one lookahead.
		scan.Limit = min(left, p.skip+q.Limit+1-len(p.cards), (l.budget.MaxDocuments-l.budget.Charged)/2)
		if p.last.Path == "" {
			scan.Limit = 1
		}
		rows, err := l.budget.window(l.tx, &scan)
		if err == nil {
			err = l.consume(&p, rows, q)
		}
		if errors.Is(err, readmodel.ErrBudgetExhausted) && p.last.Path != "" {
			p.more = true
			return p, nil
		}
		if err != nil || p.more || len(rows) < scan.Limit {
			return p, err
		}
		left -= len(rows)
		scan, err = scan.AfterRow(p.last)
		if err != nil {
			return p, err
		}
	}
	p.more = true
	return p, nil
}

func (l *mcpList) consume(p *mcpPage, rows []docstore.ScanRow, q mcpoauth.ReadQuery) error {
	ids := make([]string, len(rows))
	for i, r := range rows {
		ids[i] = path.Base(r.Path)
	}
	markers, err := l.GetMany("deleted_conversations", ids)
	if err != nil {
		return err
	}
	if err := prepareWindow(l.cards, rows); err != nil {
		return err
	}
	for i, r := range rows {
		if !markers[i].Exists && !p.pin(r) && listedMCP(r, q) {
			// The ingest lookahead needs only the next completed position.
			if p.ingest != nil && len(p.cards) == q.Limit && r.Fields["status"] == "completed" {
				p.more = true
				return nil
			}
			if err := l.admit(p, r, ids[i], q); err != nil || p.more {
				return err
			}
		}
		p.last = r
	}
	return nil
}

func (l *mcpList) admit(p *mcpPage, r docstore.ScanRow, id string, q mcpoauth.ReadQuery) error {
	view, err := l.project(r, id)
	if errors.Is(err, disclosure.ErrHidden) || errors.Is(err, disclosure.ErrPairingUnknown) || errors.Is(err, ErrMissing) {
		return nil
	}
	if err != nil {
		return err
	}
	if p.ingest != nil && r.Fields["status"] != "completed" {
		if inFlight(r) {
			if len(p.pending) == 20 {
				p.more = true
				return nil
			}
			p.pending = append(p.pending, id)
		}
		return nil
	}
	if p.skip > 0 {
		p.skip--
		return nil
	}
	if len(p.cards) == q.Limit {
		p.more = true
		return nil
	}
	r.Fields = view
	card, err := l.render(r, q)
	if errors.Is(err, ErrMissing) {
		return nil
	}
	if err != nil {
		return err
	}
	p.remaining -= mcpSize(card) + 2
	if p.remaining < 0 {
		if len(p.cards) == 0 {
			return mcpoauth.ReadError(400, "Request fewer card fields.")
		}
		p.more, p.sizeLimited = true, true
		return nil
	}
	p.cards = append(p.cards, card)
	if l.unreadable {
		p.unreadable++
	}
	return nil
}

func (l *mcpList) project(r docstore.ScanRow, id string) (readmodel.Row, error) {
	if stored := r.Fields["id"]; stored != nil && stored != id {
		return nil, ErrMissing
	}
	r.Fields["id"] = id
	allowed, err := l.cards.Allowed(r.Fields)
	if err != nil {
		return nil, err
	}
	if !allowed {
		return nil, disclosure.ErrHidden
	}
	l.speech = nil
	var revision, correction string
	view, err := l.cards.ProjectListed(r.Fields, func() ([]any, error) {
		row, loadErr := l.loadSpeech(id)
		if loadErr != nil {
			return nil, loadErr
		}
		revision, correction = row.mcpRevision, row.mcpCorrection
		segments, loadErr := l.store.mcpSegments(l.uid, row)
		if loadErr != nil {
			return nil, loadErr
		}
		lines := make([]any, len(segments))
		for i, seg := range segments {
			lines[i] = seg
		}
		return lines, nil
	})
	l.unreadable = errors.Is(err, crypt.ErrUnreadable) || errors.Is(err, storedcodec.ErrUndecodable) || errors.Is(err, errBadCorrection)
	if l.unreadable && r.Fields["is_locked"] == true {
		// Python never lists a locked card whose lines it could not check.
		return nil, disclosure.ErrHidden
	}
	if l.unreadable {
		// As in visible_cards, keep only the owner's card metadata. A title
		// (including a user override) may describe speech we cannot check.
		view = readmodel.Row{
			"id": id, "created_at": r.Fields["created_at"], "started_at": r.Fields["started_at"],
			"finished_at": r.Fields["finished_at"], "status": r.Fields["status"],
			"source": r.Fields["source"], "discarded": r.Fields["discarded"],
		}
	} else if err != nil {
		return nil, err
	}
	return l.reuseSpeech(r, view, revision, correction)
}

func (l *mcpList) loadSpeech(id string) (storedDetail, error) {
	docs, err := l.GetMasked("conversations", []string{id}, strings.Fields(mcpDetailMask))
	if err != nil {
		return storedDetail{}, err
	}
	if !docs[0].Exists {
		return storedDetail{}, ErrMissing
	}
	r := docstore.ScanRow{Fields: docs[0].Fields}
	row, err := storedProjection(r.Fields)
	if err != nil {
		return storedDetail{}, err
	}
	err = l.store.prepareMCPSpeech(l.tx, l.uid, id, &row, r, l.budget)
	return row, err
}

func (l *mcpList) render(r docstore.ScanRow, q mcpoauth.ReadQuery) (mcpDoc, error) {
	card, err := mcpCard(r, q.Zone)
	if err != nil {
		return nil, err
	}
	card, err = selectMCPFields(card, q.Fields)
	if err != nil {
		return nil, err
	}
	if q.IncludeTranscript {
		err = l.listSpeech(q, r, card)
	}
	return card, err
}

func (l *mcpList) listSpeech(q mcpoauth.ReadQuery, r docstore.ScanRow, card mcpDoc) error {
	if r.Fields["is_locked"] == true {
		card["transcript_error"] = mcpDoc{"code": "paid_plan_required", "message": "A paid plan is required to access this conversation."}
		return nil
	}
	if l.unreadable {
		return nil
	}
	q.Cursor, q.Offset, q.ID = "", 0, mcpValue[string](card["id"])
	q.Fields, q.FieldSelection, q.Participants, q.Summary = nil, nil, true, false
	if !q.ExplicitFormat {
		q.Format = "lines"
	}
	var row storedDetail
	if l.speech != nil {
		row = *l.speech
	} else {
		var err error
		row, err = l.loadSpeech(q.ID)
		if err != nil {
			return err
		}
	}
	page, err := l.store.mcpTranscript(l.uid, row, mcpDoc{}, q)
	if err != nil {
		return err
	}
	for _, key := range []string{"transcript", "transcript_segments", "transcript_range"} {
		if v, ok := mcpValue[mcpDoc](page["conversation"])[key]; ok {
			card[key] = v
		}
	}
	card["total_segments"], card["transcript_truncated"], card["transcript_next_cursor"] = page["total_segments"], page["truncated"], page["next_cursor"]
	return nil
}

func (l *mcpList) reuseSpeech(r docstore.ScanRow, view readmodel.Row, revision, correction string) (readmodel.Row, error) {
	var err error
	// Reuse the decoded projection, including when the entire card fits.
	if lines, loaded := view["transcript_segments"].([]any); loaded {
		if disclosure.NeedsProjection(r.Fields) && !disclosure.NeedsProjection(view) {
			revision, err = cutRevision(lines)
			if err != nil {
				return nil, err
			}
		}
		l.speech = &storedDetail{Transcript: openedEnhancedParts(lines), mcpRevision: revision, mcpCorrection: correction}
		delete(view, "transcript_segments")
	}
	// Keep paging and access metadata on an interval view.
	for _, key := range []string{"arrival_at", "is_locked", "home_hidden"} {
		if value, ok := r.Fields[key]; ok {
			view[key] = value
		}
	}
	return view, nil
}
