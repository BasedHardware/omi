package pagefill

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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
			// Python's own clock reads are not comparable for a case recorded alone (RECORD).
			if c.Expect.Ticks != nil && x.clk.n != *c.Expect.Ticks {
				t.Errorf("clock reads: got %d, want %d", x.clk.n, *c.Expect.Ticks)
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

// checkWindows holds Go's reads to Python's: the same queries, never a larger limit, and
// exactly the rows Python pulled from each, since both stop a streamed window at the same row
// (a limit cut by the budget included, with the row that ran the budget out).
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
		case len(res) != w.Pulled:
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
		scout := Scout(c.Params.IncludeRecordings, c.Params.HideHome)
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

// TestRestartServesPageOne: a Home continuation the route restarts (HomeMode.Restart) drops its
// offset and cursor before the offset rule, as routers/conversations.py read_page does.
func TestRestartServesPageOne(t *testing.T) {
	o := loadOracle(t)
	i := slices.IndexFunc(o.Cases, func(c oracleCase) bool { return c.Name == "home-recent-then-tail" })
	c := o.Cases[i]
	want := fillCase(o, c)
	r, m, _ := request(c)
	r.Offset, m.Restart = 50, true
	src := newSource(o.Datasets[c.Data])
	hidden := map[string]bool{}
	for _, id := range c.Hidden {
		hidden[id] = true
	}
	got, err := Fill(src, r, m, nil, &readmodel.Position{CreatedAt: epoch, ID: "c0001"},
		func(f map[string]any) (bool, error) { return !hidden[idOf(f)], nil }, Scout(false, true),
		func(s readmodel.Stored) (readmodel.Row, bool, error) { return readmodel.Row(s.Fields), true, nil },
		mint, &readmodel.Budget{MaxDocuments: 25_000, ReadDeadline: epoch.Add(time.Hour)}, &ticks{base: epoch})
	if err != nil {
		t.Fatal(err)
	}
	if got.Checkpoint != want.result.Checkpoint || len(got.Rows) != len(want.result.Rows) {
		t.Fatalf("restart: got %+v (%d rows), want page one %+v (%d rows)",
			got.Checkpoint, len(got.Rows), want.result.Checkpoint, len(want.result.Rows))
	}
}

// TestPrepareErrors: a preparation error propagates, unless it is readmodel.ErrBudgetExhausted or
// the read is past its deadline, where Python returns the truncated prefix.
func TestPrepareErrors(t *testing.T) {
	o := loadOracle(t)
	i := slices.IndexFunc(o.Cases, func(c oracleCase) bool { return c.Name == "home-page-one" })
	c := o.Cases[i]
	unavailable := errors.New("transcript unavailable")
	for _, tc := range []struct {
		name    string
		left    time.Duration // read time left when the second row fails; -1 leaves it far
		overrun bool          // the failing read overspent the budget
		wantErr bool
	}{
		{"plain error", -1, false, true},
		{"within the rpc guard, before the deadline", 20 * time.Millisecond, false, true},
		{"at the deadline", 0, false, false},
		{"budget overspent", -1, true, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r, m, cur := request(c)
			b := &readmodel.Budget{MaxDocuments: 25_000, ReadDeadline: epoch.Add(time.Hour)}
			clk := &ticks{base: epoch}
			calls := 0
			got, err := Fill(newSource(o.Datasets[c.Data]), r, m, nil, cur,
				func(map[string]any) (bool, error) { return true, nil }, nil,
				func(s readmodel.Stored) (readmodel.Row, bool, error) {
					calls++
					if calls < 2 {
						return readmodel.Row(s.Fields), true, nil
					}
					if tc.overrun {
						b.Charged = b.MaxDocuments + 1
						return nil, false, fmt.Errorf("overlay read: %w", readmodel.ErrBudgetExhausted)
					}
					if tc.left >= 0 {
						b.ReadDeadline = epoch.Add(time.Duration(clk.n)*time.Second + tc.left)
					}
					return nil, false, unavailable
				}, mint, b, clk)
			if tc.wantErr {
				if !errors.Is(err, unavailable) {
					t.Fatalf("got %v, want the preparation error", err)
				}
				return
			}
			if err != nil || !got.Truncated || len(got.Rows) != 1 {
				t.Fatalf("got %v, truncated %v, %d rows; want a one-row truncated prefix", err, got.Truncated, len(got.Rows))
			}
		})
	}
}

// TestVisibleErrors: a visibility error propagates; a budget error from it truncates the page.
func TestVisibleErrors(t *testing.T) {
	o := loadOracle(t)
	i := slices.IndexFunc(o.Cases, func(c oracleCase) bool { return c.Name == "home-page-one" })
	c := o.Cases[i]
	broken := errors.New("visibility read failed")
	for _, tc := range []struct {
		name    string
		err     error
		wantErr bool
	}{
		{"plain error", broken, true},
		{"budget", readmodel.ErrBudgetExhausted, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r, m, cur := request(c)
			calls := 0
			got, err := Fill(newSource(o.Datasets[c.Data]), r, m, nil, cur,
				func(map[string]any) (bool, error) {
					calls++
					if calls < 3 {
						return true, nil
					}
					return false, tc.err
				}, nil,
				func(s readmodel.Stored) (readmodel.Row, bool, error) { return readmodel.Row(s.Fields), true, nil },
				mint, &readmodel.Budget{MaxDocuments: 25_000, ReadDeadline: epoch.Add(time.Hour)}, &ticks{base: epoch})
			if tc.wantErr {
				if !errors.Is(err, broken) {
					t.Fatalf("got %v, want the visibility error", err)
				}
				return
			}
			if err != nil || !got.Truncated || len(got.Rows) != 2 || !got.HasMore || got.StorageRows != 2 {
				t.Fatalf("got %v, %+v with %d rows; want a two-row truncated page", err, got.Checkpoint, len(got.Rows))
			}
		})
	}
}

// TestRefillAfterNonTimestampIsTheSentinel: the integration counts this refusal by matching
// ErrRefillNotTimestamp, so it must be the exported sentinel, not text.
func TestRefillAfterNonTimestampIsTheSentinel(t *testing.T) {
	_, err := after(&readmodel.Stored{ID: "c1", Fields: map[string]any{"created_at": "2026-12-15"}})
	if !errors.Is(err, ErrRefillNotTimestamp) {
		t.Fatalf("after(non-timestamp) = %v; want ErrRefillNotTimestamp", err)
	}
}

func TestHomeTailGuardKeepsRecentCursor(t *testing.T) {
	recent := readmodel.Position{CreatedAt: epoch.Add(time.Hour), ID: "new"}
	src := &fakeSource{rows: []readmodel.Stored{
		{ID: recent.ID, Fields: map[string]any{"created_at": recent.CreatedAt, "discarded": false, "home_list_visible": true}},
		{ID: "old", Fields: map[string]any{"created_at": epoch.Add(-time.Hour), "discarded": false}},
	}}
	clk := &clock.Fixed{T: epoch}
	read := func(cur *readmodel.Position) readmodel.PageResult {
		b := &readmodel.Budget{MaxDocuments: 10, ReadDeadline: clk.T.Add(time.Second)}
		page, err := Fill(src, readmodel.ListRequest{Limit: 2}, readmodel.HomeMode{Cutoff: &epoch}, nil, cur,
			func(map[string]any) (bool, error) { return true, nil }, nil,
			func(s readmodel.Stored) (readmodel.Row, bool, error) {
				if s.ID == recent.ID {
					clk.T = b.ReadDeadline.Add(-49 * time.Millisecond)
				}
				return readmodel.Row{"id": s.ID}, true, nil
			}, mint, b, clk)
		if err != nil {
			t.Fatal(err)
		}
		return page
	}
	page := read(nil)
	if !page.Truncated || !page.HasMore || page.NextCursor != mint(recent, branchRecent) || len(src.windows) != 1 {
		t.Fatalf("interrupted page: %+v", page)
	}
	if next := read(&recent); next.Truncated || len(next.Rows) != 1 || next.Rows[0]["id"] != "old" {
		t.Fatalf("resumed page: %+v", next)
	}
}
