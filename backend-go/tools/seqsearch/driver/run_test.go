//go:build seqsearch

package main

import (
	"flag"
	"fmt"
	"os"
	"runtime/pprof"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/tools/seqsearch"
)

var (
	seed    = flag.Uint64("seq.seed", 1, "search seed")
	minutes = flag.Float64("seq.minutes", 1, "how long to search")
	limit   = flag.Int("seq.runs", 0, "stop after this many sequences instead")
	length  = flag.Int("seq.length", 24, "longest sequence")
	replay  = flag.String("seq.replay", "", "run this one sequence and show every step")
)

func TestSequences(t *testing.T) {
	w := openWorld(t)
	defer w.halt()
	if *replay != "" {
		events, err := seqsearch.Parse(*replay)
		if err != nil {
			t.Fatal(err)
		}
		w.trace = true
		for _, b := range w.run(events).Broken {
			t.Error(b)
		}
		return
	}
	report := seqsearch.Search(seqsearch.Config{Seed: *seed, Length: *length, Runs: *limit, Now: time.SeqReal,
		Until: time.SeqReal().Add(time.Duration(*minutes * float64(time.Minute))), Log: os.Stdout}, w.run)
	fmt.Printf("seed %d: %d sequences and %d shrinking runs in %s, %d states, %d transitions, %d distinct failures\n", *seed,
		report.Runs, report.ShrinkRuns, report.Elapsed.Round(time.Second), report.States, report.Transitions, len(report.Failures))
	if len(w.net.odd) > 0 {
		t.Errorf("requests to services nobody fakes: %v", w.net.odd)
	}
	if report.Err != nil {
		t.Fatal(report.Err)
	}
	if len(report.Failures) > 0 {
		t.Fail()
	}
}

// run applies one sequence to a clean world, lets it go quiet, repeats every send, and checks.
func (w *world) run(events []seqsearch.Event) (out seqsearch.Result) {
	defer func() {
		if r := recover(); r != nil && !w.trace {
			out.Err = fmt.Errorf("the tool failed: %v", r)
		} else if r != nil {
			panic(r)
		}
	}()
	defer func(from time.Time) {
		if took := time.SeqReal().Sub(from); took > 10*time.Second {
			fmt.Printf("slow: %s for %s\n", took.Round(time.Second), seqsearch.Format(events))
		}
	}(time.SeqReal())
	dog := time.AfterFunc(8*time.Second, func() {
		f, _ := os.Create(fmt.Sprintf("/tmp/claude-0/s/886613888443/scratchpad/dog%d.txt", os.Getpid()))
		pprof.Lookup("goroutine").WriteTo(f, 2)
		f.Close()
	})
	defer dog.Stop()
	w.reset()
	before := w.state()
	for _, e := range events {
		if w.trace {
			w.t.Logf("%s", e)
		}
		w.apply(e)
		after := w.state()
		for id, now := range after {
			if before[id] != now {
				out.Edges = append(out.Edges, before[id]+" | "+string(e.Op)+" "+e.Arg+" | "+now)
			}
		}
		if w.trace {
			for id, now := range after {
				w.t.Logf("    %.20s: %s", id, now)
			}
		}
		before = after
	}
	slices.Sort(out.Edges)
	w.quiet()
	v := w.view()
	w.repeat()
	again := w.view()
	v.Again = &again
	if w.trace {
		for _, c := range v.Cards {
			w.t.Logf("card %.24s %q busy=%v noted=%v %q", c.ID, c.Title, c.Busy, c.Noted, strings.Fields(c.Text))
		}
		w.t.Logf("uploads %v", v.Uploads)
	}
	out.Broken = seqsearch.Check(w.m, v)
	return out
}

// quiet lets everything that is due happen: senders retry, recordings end, and the worker's
// passes run while more than a day goes by, far past every backoff.
func (w *world) quiet() {
	w.faults.arm("", 0, false)
	for range 2 {
		w.resend(false)
	}
	for rec := range seqsearch.Recordings {
		if w.begun[rec] {
			w.close(rec)
		}
	}
	for _, wait := range []string{"11s", "61s", "7m", "11m", "16m", "16m", "31m", "31m", "61m", "61m", "7h", "7h", "25h", "25h"} {
		w.settle(wait)
		if w.idle() {
			break
		}
	}
	w.settle("61m")
}

func (w *world) settle(wait string) {
	w.apply(seqsearch.Event{Op: seqsearch.Tick, Arg: wait})
	w.pass("expire")
	w.gpu()
	w.vendors()
	w.apply(seqsearch.Event{Op: seqsearch.Tick, Arg: "11s"})
	for _, name := range []string{"promote", "reopen", "publish", "publish", "summary"} {
		w.pass(name)
	}
	w.notes(true)
}

// resend sends pieces again: those whose sender never heard back, or all accepted ones.
func (w *world) resend(accepted bool) {
	for rec := range seqsearch.Recordings {
		for piece := range seqsearch.Pieces {
			if route, tried := w.routes[[2]int{rec, piece}]; tried && w.m.IsAccepted(rec, piece) == accepted {
				w.upload(rec, piece, 1, route)
			}
		}
	}
}

// repeat sends every piece that did not fail once more, which must change nothing.
func (w *world) repeat() {
	v := w.view()
	for rec := range seqsearch.Recordings {
		for piece := range seqsearch.Pieces {
			k := [2]int{rec, piece}
			if state, known := v.Uploads[k]; known && !state.Failed {
				w.upload(rec, piece, 1, w.routes[k])
			}
		}
	}
	w.settle("61s")
	w.settle("61m")
}

// idle reports that the worker owes nothing. It only shortens the wait.
func (w *world) idle() bool {
	var busy bool
	if err := w.admin.QueryRow(w.base, `SELECT EXISTS(SELECT 1 FROM session_chunks WHERE state IN ('pending','reserved'))
		OR EXISTS(SELECT 1 FROM sessions WHERE revision>flushed OR summary_at IS NULL OR dirty_since IS NOT NULL)`).Scan(&busy); err != nil {
		w.t.Fatal(err)
	}
	return !busy
}

// state describes each session by which facts are set, not by times or names, so that the
// graph of states stays finite. It reads whole rows, to survive schema changes.
func (w *world) state() map[string]string {
	rows, err := w.admin.Query(w.base, `SELECT s.session_id, concat_ws(' ', s.kind,
		(SELECT string_agg(key,',' ORDER BY key) FROM jsonb_each(to_jsonb(s)) WHERE value<>'null'
			AND (key LIKE '%\_at' OR key IN ('finish','conversation_id','dirty_since','summary_disposition'))),
		CASE WHEN s.revision>s.flushed THEN 'behind' END,
		(SELECT string_agg(state||'/'||route||'x'||LEAST(n,2)||tries,',' ORDER BY state,route,tries) FROM
			(SELECT state,route,CASE WHEN attempts>1 THEN 'retry' ELSE '' END AS tries,count(*) AS n FROM session_chunks c
			WHERE c.uid=s.uid AND c.session_id=s.session_id GROUP BY 1,2,3) g))
		FROM sessions s`)
	if err != nil {
		w.t.Fatal(err)
	}
	out := map[string]string{}
	var id, facts string
	if _, err := pgx.ForEachRow(rows, []any{&id, &facts}, func() error { out[id] = facts; return nil }); err != nil {
		w.t.Fatal(err)
	}
	return out
}
