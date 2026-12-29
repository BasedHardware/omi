package conversationviews

import (
	"context"
	"errors"
	"maps"
	"slices"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ReviewFields reads the original capture alongside the pairing check.
func (s *Store) ReviewFields() []string { return disclosure.ReviewFields() }

// ReviewLines returns a check for each reduced card. A nil check means
// no anchor can be vouched for. Intact cards need no matching at all.
// Every document read here comes out of allowance, which the request's pages share.
func (s *Store) ReviewLines(ctx context.Context, tx docstore.TenantReadTx, uid string, rows map[string]docstore.Snapshot, marked docstore.DeletedSet, verify map[string]bool, allowance *int) (map[string]review.Capture, error) {
	ctx, cancel, b := s.viewContext(ctx)
	defer cancel()
	b.MaxDocuments = *allowance
	defer func() { *allowance -= b.Charged }()
	reader := speechReader{tx, b, pageMarkers{}}
	for id, gone := range marked {
		reader.markers[id] = markerState{gone, true}
	}
	cards := disclosure.OwnerPage(reviewReader{reader}, uid)
	checks := map[string]review.Capture{}
	err := cards.PrepareReview(rows)
	if err != nil && !errors.Is(err, readmodel.ErrBudgetExhausted) && !errors.Is(err, disclosure.ErrHidden) {
		return nil, err
	}
	for _, id := range slices.Sorted(maps.Keys(rows)) {
		f := rows[id].Fields
		checks[id] = review.Capture{Cut: true}
		if f == nil || f["id"] != nil && f["id"] != id || f["sync_merged_into"] != nil && f["sync_merged_into"] != "" {
			continue
		}
		f["id"] = id
		selection, projectErr := s.reviewAnchors(ctx, tx, uid, id, f, cards, b, verify[id])
		selection.Removed = selection.Cut && cards.Removed(id)
		switch {
		case errors.Is(projectErr, disclosure.ErrHidden), errors.Is(projectErr, disclosure.ErrPairingUnknown), errors.Is(projectErr, readmodel.ErrBudgetExhausted):
			checks[id] = review.Capture{Cut: true, Removed: cards.Removed(id)}
		case projectErr != nil:
			return nil, projectErr
		default:
			checks[id] = selection
		}
	}
	return checks, ctx.Err()
}

func (s *Store) reviewAnchors(ctx context.Context, tx docstore.TenantReadTx, uid, id string, f map[string]any, cards *disclosure.Cards, b *viewBudget, verify bool) (review.Capture, error) {
	if allowed, err := cards.Allowed(f); err != nil || !allowed {
		return review.Capture{Cut: true}, err
	}
	load := sync.OnceValues(func() ([]any, error) {
		var spent error
		if m, ok := f["transcript_segments"].(map[string]any); ok && m["conversation_id"] != id {
			return nil, disclosure.ErrHidden
		}
		decoded := storedcodec.Transcript(s.codec, uid, f, s.parts(ctx, tx, id, &b.Budget, &spent))
		if spent != nil {
			return nil, spent
		}
		if decoded.Outcome != "ok" {
			return nil, disclosure.ErrHidden
		}
		return decoded.Segments, nil
	})
	view, reduced, err := cards.Review(f, load)
	if err != nil || !reduced && !verify {
		return review.Capture{}, err
	}
	original, err := load()
	var kept any = original
	if reduced {
		kept = view["transcript_segments"]
	}
	return review.Capture{Cut: reduced, Keeps: rowprep.RetainedAnchors(original, kept)}, err
}

// Reserve room for markers before loading sources. If a batch cannot fit,
// individual cards can still use the remaining allowance and cached reads.
type reviewReader struct{ speechReader }

func (r reviewReader) fits(ids []string, cost int) bool {
	for _, id := range ids {
		if _, known := r.markers[id]; !known {
			cost++
		}
	}
	return cost <= r.budget.MaxDocuments-r.budget.Charged
}

func (r reviewReader) GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error) {
	if !r.fits(ids, len(ids)) {
		return nil, readmodel.ErrBudgetExhausted
	}
	return r.speechReader.GetMasked(collection, ids, fields)
}

func (r reviewReader) GetMany(collection string, ids []string) ([]docstore.Snapshot, error) {
	if !r.fits(ids, 0) {
		return nil, readmodel.ErrBudgetExhausted
	}
	return r.speechReader.GetMany(collection, ids)
}
