package conversationviews

import (
	"errors"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Home prepares full rows, including multipart transcripts, before this
// checkpoint. Only the checked rows can leave the read transaction.
func (s *Store) mixedHome(tx docstore.TenantReadTx, uid string, rows []readmodel.Row, b *readmodel.Budget) ([]readmodel.Row, error) {
	budget := &viewBudget{Budget: *b, clk: s.list.clk}
	defer func() { *b = budget.Budget }()
	cards := disclosure.OwnerPage(speechReader{tx, budget, pageMarkers{}}, uid).WithClaimedSources()
	if err := cards.PrepareMixed(rows); err != nil {
		return nil, err
	}
	out := rows[:0]
	for _, row := range rows {
		shown, err := mixedView(cards, row)
		if errors.Is(err, ErrMissing) {
			continue
		}
		if err != nil {
			return nil, err
		}
		out = append(out, shown)
	}
	return out, nil
}

func mixedView(cards *disclosure.Cards, row readmodel.Row) (readmodel.Row, error) {
	if !disclosure.Mixed(row) || truthy(row["is_locked"]) {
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
	if !disclosure.Mixed(fields) || row.Locked {
		return row, fields, nil
	}
	segments, err := s.mcpSegments(uid, row)
	if err != nil {
		return storedDetail{}, nil, err
	}
	lines := make([]any, len(segments))
	for i, line := range segments {
		lines[i] = line
	}
	prepared := maps.Clone(fields)
	prepared["id"], prepared["transcript_segments"] = row.ID, lines
	view, err := mixedView(cards, prepared)
	if err != nil {
		return storedDetail{}, nil, err
	}
	if disclosure.Mixed(view) {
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
