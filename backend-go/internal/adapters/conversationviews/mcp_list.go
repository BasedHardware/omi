package conversationviews

import (
	"errors"
	"path"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Share the snapshot, source cache and document allowance across refills.
type mcpList struct {
	speechReader
	store *Store
	uid   string
	cards *disclosure.Cards
	cut   map[string]storedDetail
}

func (s *Store) newMCPList(tx docstore.TenantReadTx, uid string, b *viewBudget) *mcpList {
	b.MaxDocuments = min(b.MaxDocuments, 500)
	b.Charged = 0
	reader := speechReader{tx, b, pageMarkers{}}
	return &mcpList{speechReader: reader, store: s, uid: uid, cards: disclosure.OwnerPage(reader, uid), cut: make(map[string]storedDetail)}
}

func mcpListError(err error) error {
	if errors.Is(err, readmodel.ErrBudgetExhausted) || errors.Is(err, disclosure.ErrUnread) || errors.Is(err, docstore.ErrDeletionsUnread) {
		return mcpoauth.ReadError(503, "Conversation list temporarily unavailable. Retry shortly.")
	}
	return err
}

// Check source visibility before counting the offset, limit or lookahead.
func (l *mcpList) visible(window []docstore.ScanRow, q mcpoauth.ReadQuery) ([]docstore.ScanRow, error) {
	var ids []string
	var candidates []docstore.ScanRow
	for _, r := range window {
		if listedMCP(r, q) {
			ids = append(ids, path.Base(r.Path))
			candidates = append(candidates, r)
		}
	}
	markers, err := l.GetMany("deleted_conversations", ids)
	if err != nil {
		return nil, err
	}
	out := candidates[:0]
	for i, r := range candidates {
		if markers[i].Exists {
			continue
		}
		view, projectErr := l.project(r, ids[i])
		if errors.Is(projectErr, disclosure.ErrHidden) || errors.Is(projectErr, disclosure.ErrPairingUnknown) || errors.Is(projectErr, ErrMissing) {
			continue
		}
		if projectErr != nil {
			return nil, projectErr
		}
		r.Fields = view
		out = append(out, r)
	}
	return out, nil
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
	if err != nil {
		return nil, err
	}
	// Keep a cut transcript bound to the same continuation as a detail read.
	if _, cut := view["transcript_segments"]; cut {
		row, e := storedProjection(view)
		if e != nil {
			return nil, e
		}
		row.mcpRevision, row.mcpCorrection = revision, correction
		l.cut[id] = row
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

// The second result counts consumed rows, including skipped cards. An
// oversized card stays on the next page and cannot be the first card.
func (l *mcpList) render(rows []docstore.ScanRow, q mcpoauth.ReadQuery) ([]mcpDoc, int, error) {
	out := make([]mcpDoc, 0, len(rows))
	remaining := 55000
	for i, r := range rows {
		card, err := mcpCard(r, q.Zone)
		if err != nil {
			return nil, 0, err
		}
		card, err = selectMCPFields(card, q.Fields)
		if err != nil {
			return nil, 0, err
		}
		if q.IncludeTranscript {
			err = l.listSpeech(q, r, card)
			if errors.Is(err, ErrMissing) {
				continue
			}
			if err != nil {
				return nil, 0, err
			}
		}
		remaining -= mcpSize(card) + 2
		if remaining < 0 {
			if len(out) == 0 {
				return nil, 0, mcpoauth.ReadError(400, "Request fewer card fields.")
			}
			return out, i, nil
		}
		out = append(out, card)
	}
	return out, len(rows), nil
}

func (l *mcpList) listSpeech(q mcpoauth.ReadQuery, r docstore.ScanRow, card mcpDoc) error {
	if r.Fields["is_locked"] == true {
		card["transcript_error"] = mcpDoc{"code": "paid_plan_required", "message": "A paid plan is required to access this conversation."}
		return nil
	}
	q.Cursor, q.Offset, q.ID = "", 0, mcpValue[string](card["id"])
	q.Fields, q.FieldSelection, q.Participants, q.Summary = nil, nil, true, false
	if !q.ExplicitFormat {
		q.Format = "lines"
	}
	row, cut := l.cut[q.ID]
	if !cut {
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
