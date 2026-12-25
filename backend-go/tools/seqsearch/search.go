package seqsearch

import (
	"fmt"
	"io"
	"math/rand/v2"
	"regexp"
	"slices"
	"strings"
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
func Search(cfg Config, run Runner) (report Report) {
	gen := generator{rand.New(rand.NewPCG(cfg.Seed, 0x5eed))}
	edges, states, failures, pool := map[string]bool{}, map[string]bool{}, map[string]bool{}, [][]Event{}
	started := cfg.Now()
	defer func() {
		report.States, report.Transitions, report.Elapsed = len(states), len(edges), cfg.Now().Sub(started)
	}()
	for report.Runs < cfg.Runs || cfg.Runs == 0 && cfg.Now().Before(cfg.Until) {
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
			return report
		}
		fresh := false
		for _, edge := range result.Edges {
			fresh = fresh || !edges[edge]
			edges[edge] = true
			states[edge[strings.LastIndex(edge, "|")+1:]] = true
		}
		if fresh {
			pool = append(pool, events)
		}
		for _, b := range result.Broken {
			// One failure per promise and kind of detail, whatever piece showed it.
			kind := Kind(b)
			if failures[kind] {
				continue
			}
			f := &Failure{Broken: b, Run: report.Runs, After: cfg.Now().Sub(started)}
			f.Events = Shrink(events, func(try []Event) bool {
				report.ShrinkRuns++
				return slices.ContainsFunc(run(try).Broken, func(b Broken) bool { return Kind(b) == kind })
			})
			failures[kind] = true
			report.Failures = append(report.Failures, f)
			fmt.Fprintf(cfg.Log, "FAILED at sequence %d after %s\n  %s\n  replay: %s\n", f.Run, f.After.Round(time.Second), b, Format(f.Events))
		}
	}
	return report
}

var numbered = regexp.MustCompile(`(rec|live)(\d+)|\[[^\]]*\]|\d+`)

// Kind drops numbers from a broken promise, so one defect is one failure. The lane stays,
// because each lane runs different code.
func Kind(b Broken) string {
	return b.Promise + ": " + numbered.ReplaceAllStringFunc(b.Detail, func(s string) string {
		if s[0] == 'r' || s[0] == 'l' {
			return string(Recordings[recordingOf(s)].Lane)
		}
		return "#"
	})
}

// Shrink removes events in halving blocks while the failure stays.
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
	return best
}
