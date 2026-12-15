package pagefill

import (
	"slices"
	"testing"
)

// TestPlanIsPythonsFirstWindow: Plan's first query is the window Python streams first.
func TestPlanIsPythonsFirstWindow(t *testing.T) {
	o := loadOracle(t)
	for _, c := range o.Cases {
		if c.Expect.Error != nil || len(c.Expect.Windows) == 0 {
			continue
		}
		t.Run(c.Name, func(t *testing.T) {
			r, m, cur := request(c)
			plan := Plan(r, m, nil, cur)
			w := c.Expect.Windows[0]
			sameShape(t, "plan", plan[0], w)
			if !isArchiveScan(c) && plan[0].Limit != *w.Limit {
				t.Errorf("plan limit: got %d, want %d", plan[0].Limit, *w.Limit)
			}
		})
	}
}

// TestScoutMatchesPython keeps the test's scout honest against Python's _Scout.hidden.
func TestScoutMatchesPython(t *testing.T) {
	o := loadOracle(t)
	for _, c := range o.Cases {
		scout := scoutHidden(c.Params.IncludeRecordings, c.Params.HideHome)
		var got []string
		for _, row := range o.Datasets[c.Data] {
			if scout(decodeRow(row).Fields) {
				got = append(got, idOf(row))
			}
		}
		if !slices.Equal(got, c.Scouted) {
			t.Errorf("%s: scout hides %v, Python %v", c.Name, got, c.Scouted)
		}
	}
}
