package conversationviews

import (
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A refill reuses the same snapshot, origin cache and owner hold. The
// rejected rows must be hidden during the scan that mints the cursor.
type homeDisclosure struct {
	cards    *disclosure.Cards
	budget   *viewBudget
	rejected map[string]bool
}

func (s *Store) homeDisclosure(tx docstore.TenantReadTx, uid string) *homeDisclosure {
	budget := &viewBudget{clk: s.list.clk}
	cards := disclosure.OwnerPage(speechReader{tx, budget, pageMarkers{}}, uid).WithClaimedSources()
	return &homeDisclosure{cards, budget, map[string]bool{}}
}

func (h *homeDisclosure) project(rows []readmodel.Row, b *readmodel.Budget) (bool, error) {
	h.budget.Budget = *b
	defer func() { *b = h.budget.Budget }()
	if err := h.cards.PrepareMixed(rows); err != nil {
		return false, err
	}
	withdrawn, err := h.cards.WithdrawnSources(rows)
	if err != nil {
		return false, err
	}
	refill := false
	for i, row := range rows {
		view, err := mixedView(h.cards, row)
		if err == nil && withdrawn[i] && !disclosure.NeedsProjection(row) {
			view, err = sourcedView(h.cards, row)
			if err == nil && row["status"] == "completed" && row["structured"] != nil {
				view["structured"] = row["structured"] // page_views keeps a finished note on Home.
			}
		}
		if errors.Is(err, ErrMissing) {
			id, ok := row["id"].(string)
			if !ok || id == "" || h.rejected[id] {
				return false, disclosure.ErrUnread
			}
			h.rejected[id] = true
			refill = true
			continue
		}
		if err != nil {
			return false, err
		}
		rows[i] = view
	}
	return refill, nil
}

// sourcedView is what a card cut from recordings may still show after one of them was withdrawn.
func sourcedView(cards *disclosure.Cards, row readmodel.Row) (readmodel.Row, error) {
	view, _, err := cards.Project(row)
	if errors.Is(err, disclosure.ErrHidden) {
		return nil, ErrMissing
	}
	return view, err
}

func mixedView(cards *disclosure.Cards, row readmodel.Row) (readmodel.Row, error) {
	if !disclosure.NeedsProjection(row) || truthy(row["is_locked"]) && !disclosure.StandaloneRanges(row) {
		return row, nil
	}
	allowed, err := cards.Allowed(row)
	if err != nil {
		return nil, err
	}
	if !allowed {
		return nil, ErrMissing
	}
	view, _, err := cards.Project(row)
	if errors.Is(err, disclosure.ErrHidden) {
		return nil, ErrMissing
	}
	return view, err
}

// The older detail and collection readers decode into a struct. Rebuild it
// from the reduced projection so no full-card fields are restored afterwards.
func (s *Store) mixedStored(cards *disclosure.Cards, uid string, fields readmodel.Row, row storedDetail) (storedDetail, readmodel.Row, error) {
	if !disclosure.NeedsProjection(fields) || row.Locked && !disclosure.StandaloneRanges(fields) {
		return row, fields, nil
	}
	prepared := maps.Clone(fields)
	prepared["id"] = row.ID
	if !row.Locked {
		segments, err := s.mcpSegments(uid, row)
		if err != nil {
			return storedDetail{}, nil, err
		}
		lines := make([]any, len(segments))
		for i, line := range segments {
			lines[i] = line
		}
		prepared["transcript_segments"] = lines
	}
	view, err := mixedView(cards, prepared)
	if err != nil {
		return storedDetail{}, nil, err
	}
	if disclosure.NeedsProjection(view) {
		return row, fields, nil
	}
	projected, err := storedProjection(view)
	return projected, view, err
}

func prepareWindow(cards *disclosure.Cards, rows []docstore.ScanRow) error {
	var mixed []readmodel.Row
	for _, r := range rows {
		if disclosure.Mixed(r.Fields) {
			mixed = append(mixed, r.Fields)
		}
	}
	return cards.PrepareMixed(mixed)
}

func (s *Store) listTranscript(st *readmodel.Stored, owner string, capture bool, parts func(map[string]any) ([]any, error), tx docstore.TenantReadTx, b *readmodel.Budget) (readmodel.Transcript, error) {
	decode := func() readmodel.Transcript {
		return storedcodec.Transcript(s.codec, owner, st.Fields, parts)
	}
	if !capture {
		return decode(), nil
	}
	budget := &viewBudget{Budget: *b, clk: s.list.clk}
	checked, err := disclosure.CaptureMarkers(st.Fields, speechReader{tx, budget, pageMarkers{}})
	*b = budget.Budget
	if err != nil {
		return readmodel.Transcript{}, err
	}
	fields, t, result := disclosure.CaptureList(checked, decode)
	st.Fields = fields
	s.list.metrics.captureRanges(result)
	return t, nil
}

// Keep the owner's metadata fallback on a malformed sealed transcript. No
// note, attachment or title may describe speech that could not be verified.
func mixedMetadata(cards *disclosure.Cards, row storedDetail, version time.Time) (storedDetail, time.Time, error) {
	allowed, err := cards.Allowed(row.mixedFields)
	if err != nil {
		return storedDetail{}, time.Time{}, err
	}
	if !allowed {
		return storedDetail{}, time.Time{}, ErrMissing
	}
	if !cards.PreviewAllowed(row.mixedFields) {
		row.Structured, row.UserTitle = &storedNote{}, ""
		row.HasPhotos, row.InlinePhotos = false, nil
	}
	return row, version, nil
}
