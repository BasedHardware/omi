package conversationviews

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Keep source and marker reads in the same snapshot and allowance as the scan.
// A marker can be both a neighbour's and a candidate's in a single batch.
type speechReader struct {
	tx      docstore.TenantReadTx
	budget  *viewBudget
	markers pageMarkers
}

func (r speechReader) HoldClear() (bool, error) {
	if err := r.budget.charge(1); err != nil {
		return false, err
	}
	return r.tx.HoldClear()
}

func (r speechReader) Get(path []string, dst any) (bool, error) {
	if err := r.budget.charge(1); err != nil {
		return false, err
	}
	return r.tx.Get(path, dst)
}

func (r speechReader) GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error) {
	if err := r.budget.charge(len(ids)); err != nil {
		return nil, err
	}
	return r.tx.GetMasked(collection, ids, fields)
}

func (r speechReader) GetMany(collection string, ids []string) ([]docstore.Snapshot, error) {
	if collection != "deleted_conversations" {
		return nil, docstore.ErrPath
	}
	if err := r.markers.load(ids, r.budget, r.tx.DeletedConversations); err != nil {
		return nil, err
	}
	out := make([]docstore.Snapshot, len(ids))
	for i, id := range ids {
		if !r.markers[id].checked {
			return nil, docstore.ErrDeletionsUnread
		}
		out[i].Exists = r.markers[id].gone
	}
	return out, nil
}

var errSpeechRow = errors.New("unreadable conversation")

type speechScan struct {
	speechReader
	owner string
	facts readmodel.OwnerFacts
	zone  *time.Location
	home  readmodel.HomeConfig
}

func (s *Store) newSpeechScan(tx docstore.TenantReadTx, uid string, b *viewBudget, zone string) (*speechScan, error) {
	loc, err := time.LoadLocation(zone)
	if err != nil {
		return nil, err
	}
	facts := rowfacts.New(tx, uid, s.codec, b.clk, nil, &b.Budget)
	facts.SuggestableVoices = voicefacts.New(tx, uid, s.codec, b.clk, &b.Budget)
	return &speechScan{speechReader{tx, b, pageMarkers{}}, uid, facts, loc, s.CardHome}, nil
}

func speechVisible(fields mcpDoc, now time.Time) (bool, error) {
	if truthy(fields["is_locked"]) || truthy(fields["processing_deferred"]) {
		return false, nil
	}
	return rowvisible.Visible(fields, readmodel.Visibility{Now: now})
}

// Search cannot fall back to matching uncorrected text. Keep transport and
// budget errors separate from failures to decode one conversation.
func (s *Store) searchRow(ctx context.Context, scan *speechScan, id string, f mcpDoc, now time.Time) (readmodel.Row, error) {
	if stored, ok := f["id"]; ok && stored != id {
		return nil, errSpeechRow
	}
	f["id"] = id
	if f["transcript_segments"] == nil {
		delete(f, "transcript_segments")
	}
	if m, ok := f["transcript_segments"].(mcpDoc); ok && m["format"] == multipartFormat {
		// Reserve the card marker before loading the parts.
		if keys, ok := m["parts"].([]any); ok && len(keys)+1 > scan.budget.MaxDocuments-scan.budget.Charged {
			return nil, readmodel.ErrBudgetExhausted
		}
		if m["conversation_id"] != id {
			return nil, errSpeechRow
		}
	}
	var spent error
	decoded := storedcodec.Transcript(s.codec, scan.owner, f, s.parts(ctx, scan.tx, id, &scan.budget.Budget, &spent))
	if spent != nil {
		return nil, spent
	}
	if decoded.Outcome != "ok" {
		return nil, errSpeechRow
	}
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, scan.owner, raw, compressed)
	}
	corrected := truthy(f["has_transcript_corrections"])
	delete(f, "has_transcript_corrections")
	row, ok, err := rowprep.Prepare(readmodel.Stored{ID: id, Fields: f}, decoded, scan.owner, s.codec, reveal, scan.facts, now)
	if errors.Is(err, readmodel.ErrBudgetExhausted) {
		return nil, err
	}
	if err != nil || !ok {
		return nil, errSpeechRow
	}
	if corrected {
		if err := scan.correct(id, f["transcript_correction_overlay"], row); err != nil {
			return nil, err
		}
	}
	return row, nil
}

func (scan *speechScan) correct(id string, overlay any, row readmodel.Row) error {
	if overlay == nil {
		var raw mcpDoc
		found, err := scan.Get([]string{"transcript_corrections", id}, &raw)
		if err != nil {
			return err
		}
		if !found {
			return errSpeechRow
		}
		overlay = raw
	}
	entries, err := scan.facts.Overlay(id, overlay)
	if err != nil {
		return errSpeechRow
	}
	lines, err := rowprep.CorrectSegments(mcpValue[[]any](row["transcript_segments"]), entries)
	if err != nil {
		return errSpeechRow
	}
	row["transcript_segments"] = lines
	return nil
}

func (scan *speechScan) match(row readmodel.Row, q mcpoauth.ReadQuery) (mcpDoc, string, error) {
	if err := homeproject.CardHold(row, q.Now, scan.home); err != nil {
		return nil, "", errSpeechRow
	}
	card := mcpDoc{"id": row["id"], "structured": row["structured"]}
	for _, key := range []string{"created_at", "started_at", "finished_at"} {
		if stamp, ok := row[key].(time.Time); ok {
			card[key] = mcpStamp(stamp, scan.zone)
		}
	}
	var segments []mcpDoc
	for _, v := range mcpValue[[]any](row["transcript_segments"]) {
		if line, ok := v.(mcpDoc); ok {
			segments = append(segments, line)
		}
	}
	return literalMatch(card, segments, q.Query), mcpValue[string](card["created_at"]), nil
}

func (scan *speechScan) project(cards *disclosure.Cards, row readmodel.Row, now time.Time) (readmodel.Row, error) {
	state := scan.markers[mcpValue[string](row["id"])]
	if !state.checked {
		return nil, docstore.ErrDeletionsUnread
	}
	if state.gone {
		return nil, disclosure.ErrHidden
	}
	allowed, err := cards.Allowed(row)
	if err != nil {
		return nil, err
	}
	if !allowed {
		return nil, disclosure.ErrHidden
	}
	card, _, err := cards.Project(row)
	if err != nil {
		return nil, err
	}
	visible, err := speechVisible(card, now)
	if err != nil {
		return nil, err
	}
	if !visible {
		return nil, disclosure.ErrHidden
	}
	return card, nil
}

// The single-conversation, batch and keyword paths have already hydrated
// and corrected their speech. Replace both summary and lines on a partial view.
func (s *Store) projectMCPSpeech(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, r docstore.ScanRow, b *viewBudget, row storedDetail) (storedDetail, mcpDoc, error) {
	cards := disclosure.New(speechReader{tx, b, pageMarkers{}}, uid)
	allowed, err := cards.Allowed(r.Fields)
	if err != nil {
		return storedDetail{}, nil, err
	}
	if !allowed {
		return storedDetail{}, nil, ErrMissing
	}
	// Python visible_cards returns a blank unread view for a document
	// without a transcript field. Never reuse a stored summary in that case.
	_, hasLines := r.Fields["transcript_segments"]
	if disclosure.StandaloneRanges(r.Fields) && !hasLines {
		r.Fields = mcpDoc{"id": q.ID, "created_at": r.Fields["created_at"], "started_at": r.Fields["started_at"]}
		row.Structured, row.UserTitle = nil, ""
	} else if truthy(r.Fields["v3_recording_ids"]) || disclosure.StandaloneRanges(r.Fields) {
		segments, decodeErr := s.mcpSegments(uid, row)
		if decodeErr != nil {
			return storedDetail{}, nil, decodeErr
		}
		lines := make([]any, len(segments))
		for i, seg := range segments {
			lines[i] = seg
		}
		fields := maps.Clone(r.Fields)
		fields["id"], fields["transcript_segments"] = q.ID, lines
		view, reduced, projectErr := cards.Project(fields)
		if errors.Is(projectErr, disclosure.ErrHidden) {
			return storedDetail{}, nil, ErrMissing
		}
		if projectErr != nil {
			return storedDetail{}, nil, projectErr
		}
		if reduced {
			r.Fields = view
			row, err = reducedSpeech(row, fields, view)
			if err != nil {
				return storedDetail{}, nil, err
			}
		}
	}
	card, err := mcpCard(r, q.Zone)
	return row, card, err
}

func reducedSpeech(row storedDetail, fields, view readmodel.Row) (storedDetail, error) {
	projected, err := storedProjection(view)
	if err != nil {
		return storedDetail{}, err
	}
	projected.mcpCorrection, projected.mcpRevision = row.mcpCorrection, row.mcpRevision
	if disclosure.NeedsProjection(fields) {
		projected.mcpRevision, err = cutRevision(view["transcript_segments"])
	}
	return projected, err
}

// StreamChildren charges each candidate and the minimum for an empty probe.
func (r speechReader) StreamChildren(q docstore.Stream, each func(docstore.ScanRow) (bool, error)) error {
	if err := r.budget.charge(1); err != nil {
		return err
	}
	first := true
	return r.tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
		if !first {
			if err := r.budget.charge(1); err != nil {
				return false, err
			}
		}
		first = false
		return each(row)
	})
}
