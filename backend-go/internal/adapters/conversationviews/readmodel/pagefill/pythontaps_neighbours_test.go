package pagefill

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// --- the neighbours' recorded answers ---

type prepared struct {
	row readmodel.Row
	err string
}

type neighbours struct {
	visible  map[string]map[string]bool     // case -> id + options -> visible
	prepared map[string]map[string]prepared // case -> id -> prepare answer
}

func loadNeighbours(t *testing.T) neighbours {
	t.Helper()
	nb := neighbours{visible: map[string]map[string]bool{}, prepared: map[string]map[string]prepared{}}
	for _, tap := range readmodeltest.Load(t, rowvisibleTaps, "database.conversations:is_visible_conversation") {
		in := readmodeltest.Input(t, tap)
		conv := as[map[string]any](in["conversation"])
		id := as[string](conv["id"])
		key := id + visibilityKey(in)
		answer := as[bool](readmodeltest.Return(t, tap))
		if nb.visible[tap.Case] == nil {
			nb.visible[tap.Case] = map[string]bool{}
		}
		if prev, seen := nb.visible[tap.Case][key]; seen && prev != answer {
			t.Fatalf("%s: row %s judged both ways under one option set", tap.Case, key)
		}
		nb.visible[tap.Case][key] = answer
	}
	for _, tap := range readmodeltest.Load(t, rowprepTaps, "database.conversations:prepare_conversation_for_read") {
		in := readmodeltest.Input(t, tap)
		conv := as[map[string]any](in["conversation_data"])
		id := as[string](conv["id"])
		p := prepared{err: tap.Error}
		if row, ok := readmodeltest.Return(t, tap).(map[string]any); ok {
			p.row = row
		}
		if nb.prepared[tap.Case] == nil {
			nb.prepared[tap.Case] = map[string]prepared{}
		}
		nb.prepared[tap.Case][id] = p
	}
	return nb
}

// as is v as a T, or T's zero value when v is not one (an absent or null recorded value).
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}
