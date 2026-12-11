package speakerstore

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"time"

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
	if len(ids) == 0 {
		return first, nil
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
		update := fields{"last_shown_at": now, "shown_sets": counter(state["shown_sets"]) + 1}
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
		update := fields{"consecutive_dismissals": counter(state["consecutive_dismissals"]) + 1, "last_dismissed_at": now}
		return updateState(tx, ref, exists, update)
	})
}

type issuedBinding struct {
	ref  docstore.Ref
	card fields
}

func (s *Store) recentBindings(ctx context.Context, call apix.Call, now time.Time, ids []string) ([]issuedBinding, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{
		Collection: conversations, Limit: 30, DocumentIDDescending: true,
		Fields: strings.Fields(visibilityFields + " " + confirmationField),
		Filters: []docstore.Filter{
			{Field: "discarded", Operator: "==", Value: false},
			{Field: "created_at", Operator: ">=", Value: now.Add(-48 * time.Hour)},
			{Field: "created_at", Operator: "<=", Value: now},
		},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
	}
	var bindings []issuedBinding
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		rows, readErr := tx.ScanChildren(parent, scan)
		if readErr != nil {
			return readErr
		}
		bindings = make([]issuedBinding, 0, len(rows))
		for _, row := range rows {
			card := field[fields](row.Fields, confirmationField)
			id, hasID := card["prompt_id"].(string)
			if !hasID || !slices.Contains(ids, id) || !s.visible(row.Fields, now) {
				continue
			}
			ref, refErr := docstore.Doc("users", owner, conversations, row.Path[strings.LastIndexByte(row.Path, '/')+1:])
			if refErr != nil {
				return refErr
			}
			bindings = append(bindings, issuedBinding{ref: ref, card: card})
		}
		return nil
	})
	return bindings, err
}

func (s *Store) recordBinding(ctx context.Context, call apix.Call, issued issuedBinding) error {
	return s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var raw fields
		if _, err := tx.Get(issued.ref, &raw); err != nil {
			return err
		}
		stored := field[fields](raw, confirmationField)
		if len(stored) == 0 || truthy(stored["shown"]) || !sameBinding(stored, issued.card) {
			return nil
		}
		return tx.Update(issued.ref, fields{confirmationField + ".shown": true})
	})
}

func sameBinding(stored, issued fields) bool {
	for _, key := range []string{"prompt_id", "evidence_id", "speaker_id"} {
		if !sameBindingValue(stored[key], issued[key]) {
			return false
		}
	}
	a, aList := stored["segment_ids"].([]any)
	b, bList := issued["segment_ids"].([]any)
	if !aList || !bList {
		return stored["segment_ids"] == nil && issued["segment_ids"] == nil
	}
	return slices.EqualFunc(a, b, sameBindingValue)
}

func sameBindingValue(a, b any) bool {
	switch value := a.(type) {
	case string:
		return value == b
	case int64:
		return value == b
	case nil:
		return b == nil
	default:
		return false
	}
}

func counter(value any) int64 {
	switch v := value.(type) {
	case int64:
		return v
	case float64:
		return int64(v)
	case bool:
		if v {
			return 1
		}
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		if err == nil {
			return n
		}
	}
	return 0
}
