//go:build seqsearch

package main

import (
	"flag"
	"fmt"
	"os"
	"slices"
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
		w.trace = true
		if out := w.run(must(seqsearch.Parse(*replay))); out.Err != nil || len(out.Broken) > 0 {
			t.Errorf("%v %q", out.Err, out.Broken)
		}
		return
	}
	report := seqsearch.Search(seqsearch.Config{Seed: *seed, Length: *length, Runs: *limit, Now: time.SeqReal,
		Until: time.SeqReal().Add(time.Duration(*minutes * float64(time.Minute))), Log: os.Stdout}, w.run)
	fmt.Printf("seed %d: %d sequences and %d shrinking runs in %s, %d states, %d transitions, %d distinct failures\n", *seed,
		report.Runs, report.ShrinkRuns, report.Elapsed.Round(time.Second), report.States, report.Transitions, len(report.Failures))
	if report.Err != nil || len(report.Failures) > 0 {
		t.Fatal(report.Err)
	}
}

// run applies one sequence to a clean world, lets it go quiet, repeats every send, and checks.
func (w *world) run(events []seqsearch.Event) (out seqsearch.Result) {
	defer func() {
		if r := recover(); r != nil {
			out.Err = fmt.Errorf("the tool failed: %v", r)
		}
	}()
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
			if w.trace {
				w.t.Logf("    %.20s: %s", id, now)
			}
		}
		before = after
	}
	slices.Sort(out.Edges)
	w.quiet()
	v := w.view()
	w.repeat(v)
	again := w.view()
	v.Again = &again
	if w.trace {
		for _, c := range v.Cards {
			w.t.Logf("card %.24s %q busy=%v noted=%v %q", c.ID, c.Title, c.Busy, c.Noted, c.Tokens)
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
	for range 2 { // a sender that never heard back tries again
		w.resend(func(p seqsearch.Piece) bool { return w.routes[p] != "" && !w.m.Of(p).Accepted })
	}
	for rec := range seqsearch.Recordings {
		if w.m.Live[rec] {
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
	w.build(fmt.Sprint(time.Now().Unix()))
}

// repeat sends every piece that did not fail once more, which must change nothing.
func (w *world) repeat(v seqsearch.View) {
	w.resend(func(p seqsearch.Piece) bool {
		state, known := v.Uploads[p]
		return known && !state.Failed
	})
	w.settle("61s")
	w.settle("61m")
}

func (w *world) resend(due func(seqsearch.Piece) bool) {
	for _, p := range seqsearch.All {
		if due(p) {
			w.upload(p, 1, w.routes[p])
		}
	}
}

// idle reports that the worker owes nothing. It only shortens the wait.
func (w *world) idle() bool {
	return must(pgx.CollectExactlyOneRow(must(w.admin.Query(w.base, `SELECT NOT (EXISTS(SELECT 1 FROM session_chunks WHERE state IN ('pending','reserved'))
		OR EXISTS(SELECT 1 FROM sessions WHERE revision>flushed OR summary_at IS NULL OR dirty_since IS NOT NULL))`)), pgx.RowTo[bool]))
}

// state describes each session by which facts are set, not by times or names, so that the
// graph of states stays finite. It reads whole rows, to survive schema changes.
func (w *world) state() map[string]string {
	rows := must(w.admin.Query(w.base, `SELECT s.session_id, concat_ws(' ', s.kind,
		(SELECT string_agg(key,',' ORDER BY key) FROM jsonb_each(to_jsonb(s)) WHERE value<>'null'
			AND (key LIKE '%\_at' OR key IN ('finish','conversation_id','dirty_since','summary_disposition'))),
		CASE WHEN s.revision>s.flushed THEN 'behind' END,
		(SELECT string_agg(state||'/'||route||'x'||LEAST(n,2)||tries,',' ORDER BY state,route,tries) FROM
			(SELECT state,route,CASE WHEN attempts>1 THEN 'retry' ELSE '' END AS tries,count(*) AS n FROM session_chunks c
			WHERE c.uid=s.uid AND c.session_id=s.session_id GROUP BY 1,2,3) g))
		FROM sessions s`))
	out := map[string]string{}
	var id, facts string
	must(pgx.ForEachRow(rows, []any{&id, &facts}, func() error { out[id] = facts; return nil }))
	return out
}
