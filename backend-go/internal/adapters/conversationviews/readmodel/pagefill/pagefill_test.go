package pagefill

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

func TestFillMatchesPython(t *testing.T) {
	o := loadOracle(t)
	if len(o.Cases) < 25 {
		t.Fatalf("%d cases, want at least 25", len(o.Cases))
	}
	for _, c := range o.Cases {
		t.Run(c.Name, func(t *testing.T) {
			if c.Expect.Error != nil {
				// A Home cursor that neither branch issued fails decode before page fill runs:
				// the integration decodes against both scopes and restarts at a legacy page one.
				t.Skipf("Python raised %s in cursor decode, which the integration owns", *c.Expect.Error)
			}
			x := fillCase(o, c)
			if x.err != nil {
				t.Fatal(x.err)
			}
			var want []string
			var wantCheckpoints []readmodel.Checkpoint
			for _, p := range c.Expect.Prepared {
				var id *string
				var cp map[string]any
				if err := json.Unmarshal(p[0], &id); err != nil {
					t.Fatal(err)
				}
				if err := json.Unmarshal(p[1], &cp); err != nil {
					t.Fatal(err)
				}
				if id != nil {
					want = append(want, *id)
					wantCheckpoints = append(wantCheckpoints, checkpointOf(t, cp))
				}
			}
			var got []string
			for _, row := range x.result.Rows {
				got = append(got, idOf(row))
			}
			if !slices.Equal(got, want) {
				t.Errorf("rows: got %v, want %v", got, want)
			}
			if !slices.Equal(x.result.Checkpoints, wantCheckpoints) {
				t.Errorf("checkpoints: got %v, want %v", x.result.Checkpoints, wantCheckpoints)
			}
			if wantPage := checkpointOf(t, c.Expect.Page); x.result.Checkpoint != wantPage {
				t.Errorf("page: got %+v, want %+v", x.result.Checkpoint, wantPage)
			}
			if x.result.Truncated != c.Expect.Truncated {
				t.Errorf("truncated: got %v, want %v", x.result.Truncated, c.Expect.Truncated)
			}
			if x.budget.Charged != c.Expect.Charged {
				t.Errorf("charged: got %d, want %d", x.budget.Charged, c.Expect.Charged)
			}
			if x.clk.n != c.Expect.Ticks {
				t.Errorf("clock reads: got %d, want %d", x.clk.n, c.Expect.Ticks)
			}
			checkWindows(t, c, x.src)
			var hydrates [][]string
			for _, h := range c.Expect.Hydrates {
				hydrates = append(hydrates, h.IDs)
			}
			if !slices.EqualFunc(x.src.hydrates, hydrates, slices.Equal[[]string]) {
				t.Errorf("hydrates: got %v, want %v", x.src.hydrates, hydrates)
			}
		})
	}
}

// checkWindows holds Go's reads to Python's: the same queries, never a larger limit, and the
// rows Python pulled as a prefix of Go's. A limit cut by the budget reads exactly the rows
// Python pulled, the row that ran the budget out included.
func checkWindows(t *testing.T, c oracleCase, src *fakeSource) {
	t.Helper()
	py := c.Expect.Windows
	if isArchiveScan(c) {
		// Python streams the archive with no limit; Go reads it in windows of the rows the page
		// still needs, and together they read exactly the rows Python pulled.
		if len(py) != 1 || py[0].Limit != nil {
			t.Fatalf("archive: want one unbounded Python stream, got %+v", py)
		}
		read := 0
		for i, q := range src.windows {
			py0 := py[0]
			if i > 0 {
				res := src.results[i-1]
				last := res[len(res)-1]
				at, id := key(last)
				py0.After = &struct {
					TS int64  `json:"ts"`
					ID string `json:"id"`
				}{at.UnixMicro(), id}
			}
			sameShape(t, fmt.Sprintf("archive window %d", i), q, py0)
			read += len(src.results[i])
		}
		if read != py[0].Pulled {
			t.Errorf("archive rows read: got %d, want %d", read, py[0].Pulled)
		}
		return
	}
	if len(src.windows) != len(py) {
		t.Fatalf("windows: got %d, want %d (%+v)", len(src.windows), len(py), src.windows)
	}
	for i, q := range src.windows {
		w := py[i]
		label := fmt.Sprintf("window %d", i)
		sameShape(t, label, q, w)
		res := src.results[i]
		if w.Pulled > 0 && (len(res) == 0 || res[0].ID != *w.First) {
			t.Errorf("%s first row: got %v, want %s", label, res, *w.First)
		}
		switch {
		case q.Limit > *w.Limit:
			t.Errorf("%s limit: got %d, Python %d", label, q.Limit, *w.Limit)
		case q.Limit < *w.Limit && len(res) != w.Pulled:
			t.Errorf("%s: a budget-cut window read %d rows, Python pulled %d", label, len(res), w.Pulled)
		case len(res) < w.Pulled:
			t.Errorf("%s: read %d rows, Python pulled %d", label, len(res), w.Pulled)
		}
	}
}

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

// TestBudgetCutLandsOnPythonsRow: a document budget that ends mid-page stops on the same row as
// Python, charges the same documents, and reads no row Python did not read.
func TestBudgetCutLandsOnPythonsRow(t *testing.T) {
	o := loadOracle(t)
	for _, name := range []string{"budget-cut-mid-page", "budget-cut-lean-scout", "budget-cut-lean-hydrate", "budget-cut-full-refill", "archive-budget-cut", "home-tail-budget-cut"} {
		i := slices.IndexFunc(o.Cases, func(c oracleCase) bool { return c.Name == name })
		if i < 0 {
			t.Fatalf("no oracle case %s", name)
		}
		c := o.Cases[i]
		x := fillCase(o, c)
		if x.err != nil {
			t.Fatal(x.err)
		}
		var lastPython string
		for _, p := range c.Expect.Prepared {
			if err := json.Unmarshal(p[0], &lastPython); err != nil {
				t.Fatal(err)
			}
		}
		if got := x.result.Rows[len(x.result.Rows)-1]["id"]; got != lastPython {
			t.Errorf("%s: last row %v, Python %s", name, got, lastPython)
		}
		read := 0
		for _, res := range x.src.results {
			read += len(res)
		}
		for _, h := range x.src.hydrates {
			read += len(h)
		}
		pythonRead := 0
		for _, w := range c.Expect.Windows {
			pythonRead += w.Pulled
		}
		for _, h := range c.Expect.Hydrates {
			pythonRead += len(h.IDs)
		}
		// A hydrate is one get_all, charged after it returns, so both read all of it.
		if !x.result.Truncated || x.budget.Charged != c.Expect.Charged || read > pythonRead {
			t.Errorf("%s: truncated %v, charged %d (Python %d), read %d (Python %d)",
				name, x.result.Truncated, x.budget.Charged, c.Expect.Charged, read, pythonRead)
		}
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

func TestOffsetPagesStayOnPython(t *testing.T) {
	_, err := Fill(&fakeSource{}, readmodel.ListRequest{Limit: 10, Offset: 10}, readmodel.HomeMode{}, nil, nil,
		nil, nil, nil, nil, &readmodel.Budget{}, &ticks{base: epoch})
	if !errors.Is(err, ErrUnsupported) {
		t.Fatalf("offset > 0: got %v, want ErrUnsupported", err)
	}
}
