package conversationwrites

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type fixture struct{}

func (fixture) Apply(context.Context, apix.Call, Edit) (Committed, error) {
	return Committed{}, nil
}
func (fixture) Heal(context.Context, apix.Call, string) HealResult { return NotEligible }
func (fixture) Render(context.Context, apix.Call, Committed, Kind) (map[string]any, error) {
	return map[string]any{}, nil
}
func (fixture) Visibility(context.Context, apix.Call, string, string) {}
func (fixture) PeopleStats(context.Context, apix.Call)                {}

func TestMountRequiresEffectPorts(t *testing.T) {
	f := fixture{}
	for _, tc := range []struct {
		name string
		p    Ports
		want int
	}{
		{"missing heal", Ports{Store: f, View: f.Render, Hints: f, IndexedEdits: true}, 0},
		{"indexed routes held", Ports{Store: f, Heal: f, View: f.Render, Hints: f}, 2},
		{"committed view held", Ports{Store: f, Heal: f, Hints: f, IndexedEdits: true}, 3},
		{"all Slice 1 ports", Ports{Store: f, Heal: f, View: f.Render, Hints: f, IndexedEdits: true}, 5},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := len(Unit(tc.p).Routes); got != tc.want {
				t.Errorf("mounted %d routes, want %d", got, tc.want)
			}
		})
	}
}
