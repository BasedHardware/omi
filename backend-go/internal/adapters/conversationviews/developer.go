package conversationviews

import (
	"errors"
	"maps"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// DeveloperCards shares the MCP card-page disclosure rule. Only ranged rows, and rows with a
// withdrawn source, need a transcript reload, and no lines enter the Developer response. The
// first function checks the sources of a window before the second projects its rows. A page may
// hold 200 cards with several recordings each, so it has the list allowance, not MCP's 500.
func (s *Store) DeveloperCards(tx docstore.TenantReadTx, uid string, now time.Time) (func([]docstore.ScanRow) error, func(docstore.ScanRow) (map[string]any, bool, error)) {
	list := s.newCardList(tx, uid, &viewBudget{MaxDocuments: 25_000, ReadDeadline: now.Add(24 * time.Second), clk: clock.System{}})
	withdrawn := map[string]bool{}
	check := func(rows []docstore.ScanRow) error { return withdrawnCards(list.cards, rows, withdrawn) }
	return check, func(r docstore.ScanRow) (map[string]any, bool, error) {
		if playback.Withdrawn(r.Fields) {
			return nil, false, nil // conversation_cards_page_core fills the place of a hidden card
		}
		if withdrawn[r.Path] || disclosure.StandaloneRanges(r.Fields) {
			// The reduced view deliberately omits relevance, merge and
			// protection fields. Check the original before reading speech.
			if body, visible := s.list.cfg.developerCard(r, now); !visible || body == nil {
				return nil, visible, nil
			}
			id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
			view, err := list.project(r, id)
			if errors.Is(err, disclosure.ErrHidden) || errors.Is(err, ErrMissing) || errors.Is(err, disclosure.ErrPairingUnknown) {
				return nil, false, nil
			}
			if err != nil {
				return nil, false, err
			}
			r.Fields = view
		}
		body, visible := s.list.cfg.developerCard(r, now)
		return body, visible, nil
	}
}

// developerCard applies the shared visibility and title decisions to a
// transcript-free snapshot. Locked and malformed rows consume a visible
// position before the Developer response model drops them.
func (cfg ListConfig) developerCard(r docstore.ScanRow, now time.Time) (map[string]any, bool) {
	fields := r.Fields
	visible, err := rowvisible.Visible(fields, readmodel.Visibility{Presentation: true, Now: now})
	if err != nil || !visible || fields["status"] != "completed" {
		return nil, false
	}
	id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
	row, err := storedProjection(fields)
	if err != nil || row.Locked || row.MergedInto != "" || row.ID != "" && row.ID != id || row.Structured == nil || row.CreatedAt.IsZero() ||
		row.Protection != "" && row.Protection != "standard" && row.Protection != "enhanced" {
		return nil, true
	}
	// Enhanced storage encrypts the transcript. It is outside this mask.
	note, ok := fields["structured"].(map[string]any)
	if !ok || !validCardItems(row.Structured) || !validCardLocation(fields["geolocation"]) {
		return nil, true
	}
	note = maps.Clone(note)
	note["title"] = noteTitle(row)
	note["category"] = valueOr(category(note["category"]), "other")
	body := maps.Clone(fields)
	delete(body, "deleted_spans")
	delete(body, "send_blocked_spans")
	delete(body, "v3_recording_ids")
	delete(body, "claims")
	for _, name := range append(playback.WithdrawalReadFields(), "external_data", "merge_target_job_id", "v3_derived") {
		delete(body, name)
	}
	body["id"] = id
	body["structured"] = note
	if err := homeproject.CardHold(body, now, cfg.Home); err != nil {
		return nil, true
	}
	body["participants_included"] = false
	body["participants"] = []any{}
	body["person_ids"] = []string{}
	return body, true
}

// The Developer model drops a malformed conversation after page selection.
// Do not pass through nested data in a public scalar field.
func validCardItems(note *storedNote) bool {
	for _, raw := range note.ActionItems {
		item, valid := raw.(map[string]any)
		if !valid {
			return false
		}
		if _, ok := item["description"].(string); !ok || !optionalCardFields[bool](item, "completed") ||
			!optionalCardFields[string](item, "conversation_id") ||
			!optionalCardFields[time.Time](item, "completed_at", "created_at", "updated_at", "due_at") {
			return false
		}
	}
	for _, raw := range note.Events {
		event, valid := raw.(map[string]any)
		if !valid {
			return false
		}
		_, start := event["start"].(time.Time)
		if _, ok := event["title"].(string); !ok || !start || !optionalCardFields[string](event, "description") ||
			!optionalCardFields[bool](event, "created") || !optionalCardFields[int64](event, "duration") {
			return false
		}
	}
	return true
}

func optionalCardFields[T any](row map[string]any, keys ...string) bool {
	for _, key := range keys {
		if _, ok := row[key].(T); !ok && row[key] != nil {
			return false
		}
	}
	return true
}

func validCardLocation(raw any) bool {
	if raw == nil {
		return true
	}
	loc, valid := raw.(map[string]any)
	if !valid {
		return false
	}
	switch loc["capture_source"] {
	case nil, "current_position", "last_known_position", "manual", "integration":
	default:
		return false
	}
	return cardNumber(loc["latitude"], -90, 90) && cardNumber(loc["longitude"], -180, 180) &&
		(loc["altitude"] == nil || cardNumber(loc["altitude"], -math.MaxFloat64, math.MaxFloat64)) &&
		(loc["accuracy"] == nil || cardNumber(loc["accuracy"], 0, math.MaxFloat64)) &&
		optionalCardFields[string](loc, "google_place_id", "address", "location_type") &&
		optionalCardFields[time.Time](loc, "captured_at")
}

func cardNumber(raw any, lo, hi float64) bool {
	switch n := raw.(type) {
	case int64:
		return float64(n) >= lo && float64(n) <= hi
	case float64:
		return n >= lo && n <= hi
	}
	return false
}
