package seqsearch

import (
	"fmt"
	"io"
	"math/rand/v2"
	"slices"
	"time"
)

// Result is one executed sequence.
type Result struct {
	Broken []Broken
	Edges  []string // state transitions, "before | event | after"
	Err    error    // the tool failed, which says nothing about the product
}

// Runner applies a sequence to a clean system, lets it go quiet and checks the promises.
type Runner func([]Event) Result

// Config bounds a search. A zero Runs means until the deadline.
type Config struct {
	Seed         uint64
	Length, Runs int
	Until        time.Time
	Now          func() time.Time
	Log          io.Writer
}

// Failure is one distinct broken promise with its shortest known replay.
type Failure struct {
	Broken Broken
	Events []Event
	Run    int // which sequence found it, from 1
	After  time.Duration
	Seen   int
}

// Report is the outcome of a search.
type Report struct {
	Runs, ShrinkRuns, States, Transitions int
	Failures                              []*Failure
	Elapsed                               time.Duration
	Err                                   error
}

// Search runs new and mutated sequences. The same seed gives the same sequences, as long as
// the runner is deterministic.
func Search(cfg Config, run Runner) Report {
	gen := generator{rand.New(rand.NewPCG(cfg.Seed, 0x5eed))}
	edges, states, pool := map[string]bool{}, map[string]bool{}, [][]Event{}
	failures := map[string]*Failure{}
	started := cfg.Now()
	var report Report
	finish := func() Report {
		report.States, report.Transitions, report.Elapsed = len(states), len(edges), cfg.Now().Sub(started)
		return report
	}
	for cfg.Runs == 0 || report.Runs < cfg.Runs {
		if cfg.Runs == 0 && !cfg.Now().Before(cfg.Until) {
			break
		}
		var events []Event
		if len(pool) > 0 && gen.rng.IntN(3) > 0 {
			// Newer finds sit at the end; favor them.
			events = gen.mutate(pool[len(pool)-1-min(gen.rng.IntN(len(pool)), gen.rng.IntN(len(pool)))], cfg.Length)
		} else {
			events = gen.fresh(cfg.Length)
		}
		result := run(events)
		report.Runs++
		if result.Err != nil {
			report.Err = fmt.Errorf("sequence %d (%s): %w", report.Runs, Format(events), result.Err)
			return finish()
		}
		fresh := false
		for _, edge := range result.Edges {
			fresh = fresh || !edges[edge]
			edges[edge] = true
			states[after(edge)] = true
		}
		if fresh {
			pool = append(pool, events)
		}
		for _, b := range result.Broken {
			// One failure per promise and kind of detail, whatever piece showed it.
			kind := Kind(b)
			if known := failures[kind]; known != nil {
				known.Seen++
				continue
			}
			f := &Failure{Broken: b, Run: report.Runs, After: cfg.Now().Sub(started), Seen: 1}
			f.Events = Shrink(events, func(try []Event) bool {
				report.ShrinkRuns++
				return slices.ContainsFunc(run(try).Broken, func(b Broken) bool { return Kind(b) == kind })
			})
			failures[kind] = f
			report.Failures = append(report.Failures, f)
			fmt.Fprintf(cfg.Log, "FAILED at sequence %d after %s\n  %s\n  replay: %s\n", f.Run, f.After.Round(time.Second), b, Format(f.Events))
		}
	}
	return finish()
}

func after(edge string) string {
	at := len(edge)
	for at > 0 && edge[at-1] != '|' {
		at--
	}
	return edge[at:]
}

// Kind drops numbers from a broken promise, so one defect is one failure. The lane stays,
// because each lane runs different code.
func Kind(b Broken) string {
	out, detail := []byte(b.Promise+": "), b.Detail
	for i := 0; i < len(detail); i++ {
		if c := detail[i]; c < '0' || c > '9' {
			out = append(out, c)
			continue
		}
		if i >= 3 && detail[i-3:i] == "rec" || i >= 4 && detail[i-4:i] == "live" {
			if n := int(detail[i] - '0'); n < len(Recordings) {
				out = append(out, Recordings[n].Lane...)
				continue
			}
		}
		out = append(out, '#')
	}
	return string(out)
}

// Shrink removes events in halving blocks while the failure stays, then simplifies counts.
func Shrink(events []Event, fails func([]Event) bool) []Event {
	best := slices.Clone(events)
	for size := max(1, len(best)/2); ; {
		removed := false
		for at := 0; at < len(best); {
			try := slices.Delete(slices.Clone(best), at, min(at+size, len(best)))
			if len(try) > 0 && fails(try) {
				best, removed = try, true
			} else {
				at += size
			}
		}
		if size == 1 && !removed {
			break
		}
		if !removed || size > len(best) {
			size = max(1, size/2)
		}
	}
	for i := range best {
		if best[i].N <= 1 {
			continue
		}
		try := slices.Clone(best)
		if try[i].N = 1; fails(try) {
			best = try
		}
	}
	return best
}
