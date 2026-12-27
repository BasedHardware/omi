package speakerstore

import (
	"context"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers/rules"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const confirmationField = "owner_confirmation_prompt"

// MarkShown records pacing only for a shown set. Individual issued cards can be
// acknowledged independently of the pacing record.
func (s *Store) MarkShown(ctx context.Context, call apix.Call, now time.Time, ids []string, setShown bool) (bool, error) {
	var first bool
	if setShown {
		var err error
		first, err = s.recordSet(ctx, call, now)
		if err != nil {
			return false, err
		}
	}
	bindings, err := s.recentBindings(ctx, call, now, ids)
	if err != nil {
		return false, err
	}
	for _, issued := range bindings {
		if err := s.recordBinding(ctx, call, issued); err != nil {
			return false, err
		}
	}
	return first, nil
}

func (s *Store) recordSet(ctx context.Context, call apix.Call, now time.Time) (bool, error) {
	ref, err := stateRef(call.Tenant())
	if err != nil {
		return false, err
	}
	var first bool
	err = s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var state fields
		exists, readErr := tx.Get(ref, &state)
		if readErr != nil {
			return readErr
		}
		first = !truthy(state["first_shown_at"])
		n, countErr := increment(state["shown_sets"])
		if countErr != nil {
			return countErr
		}
		update := fields{"last_shown_at": now, "shown_sets": n}
		if first {
			update["first_shown_at"] = now
		}
		if state["last_empty_check_at"] != nil {
			update["last_empty_check_at"] = docstore.DeleteField
		}
		return updateState(tx, ref, exists, update)
	})
	return first, err
}

// Dismiss increments the dismissal streak in one fenced transaction.
func (s *Store) Dismiss(ctx context.Context, call apix.Call, now time.Time) error {
	ref, err := stateRef(call.Tenant())
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var state fields
		exists, err := tx.Get(ref, &state)
		if err != nil {
			return err
		}
		streak, err := increment(state["consecutive_dismissals"])
		if err != nil {
			return err
		}
		update := fields{"consecutive_dismissals": streak, "last_dismissed_at": now}
		return updateState(tx, ref, exists, update)
	})
}

type issuedBinding struct {
	id   string
	ref  docstore.Ref
	card fields
}

func (s *Store) recentBindings(ctx context.Context, call apix.Call, now time.Time, ids []string) ([]issuedBinding, error) {
	owner := call.Tenant()
	scan := docstore.Stream{
		Collection: conversations,
		Fields:     strings.Fields(visibilityFields + " " + confirmationField),
		Filters: []docstore.Filter{
			{Field: "discarded", Operator: "==", Value: false},
			{Field: "created_at", Operator: ">=", Value: now.Add(-48 * time.Hour)},
			{Field: "created_at", Operator: "<=", Value: now},
		},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
	}
	var bindings []issuedBinding
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		bindings = nil
		// Python's internal conversation page stops at 30 visible rows
		// or the unbudgeted hidden-row skip cap, whichever comes first.
		const pageSize, skipCap = 30, 64
		visibleCount, hidden := 0, 0
		return tx.StreamChildren(scan, func(row docstore.ScanRow) (bool, error) {
			visible, err := s.Visible(row.Fields, now)
			if err != nil {
				return true, speakers.ErrInvalidState
			}
			if !visible {
				hidden++
				return hidden == skipCap, nil
			}
			visibleCount++
			issued, err := matchingBinding(owner, row, ids)
			if err != nil {
				return true, err
			}
			if issued.id != "" {
				bindings = append(bindings, issued)
			}
			return visibleCount == pageSize, nil
		})
	})
	return bindings, err
}

func (s *Store) recordBinding(ctx context.Context, call apix.Call, issued issuedBinding) error {
	owner := call.Tenant()
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var raw fields
		if _, err := tx.Get(issued.ref, &raw); err != nil {
			return err
		}
		stored := field[fields](raw, confirmationField)
		if !rules.ShouldStampShown(stored, issued.card, truthy(stored["shown"])) {
			return nil
		}
		return s.StageConversation(tx, finalization.Ref{Owner: owner, ID: issued.id}, issued.ref, fields{confirmationField + ".shown": true}, time.Time{})
	})
}

func increment(value any) (int64, error) {
	if !truthy(value) {
		return 1, nil
	}
	var n int64
	switch v := value.(type) {
	case int64:
		n = v
	case float64:
		if math.IsNaN(v) || v >= math.MaxInt64 || v < math.MinInt64 {
			return 0, speakers.ErrInvalidState
		}
		n = int64(v)
	case bool:
		n = 1
	case string:
		text := strings.TrimSpace(v)
		if strings.Contains(text, "_") {
			digit := func(b byte) bool { return b >= '0' && b <= '9' }
			for i, ch := range text {
				if ch == '_' && (i == 0 || i+1 == len(text) || !digit(text[i-1]) || !digit(text[i+1])) {
					return 0, speakers.ErrInvalidState
				}
			}
			text = strings.ReplaceAll(text, "_", "")
		}
		parsed, err := strconv.ParseInt(text, 10, 64)
		if err != nil {
			return 0, speakers.ErrInvalidState
		}
		n = parsed
	default:
		return 0, speakers.ErrInvalidState
	}
	if n == math.MaxInt64 {
		return 0, speakers.ErrInvalidState
	}
	return n + 1, nil
}

func matchingBinding(owner string, row docstore.ScanRow, ids []string) (issuedBinding, error) {
	card := field[fields](row.Fields, confirmationField)
	if card == nil && truthy(row.Fields[confirmationField]) {
		return issuedBinding{}, speakers.ErrInvalidState
	}
	id, ok := card["prompt_id"].(string)
	if !ok || !slices.Contains(ids, id) {
		return issuedBinding{}, nil
	}
	cid := row.Path[strings.LastIndexByte(row.Path, '/')+1:]
	ref, err := docstore.Doc("users", owner, conversations, cid)
	if err != nil {
		return issuedBinding{}, err
	}
	return issuedBinding{ref: ref, id: cid, card: card}, nil
}
