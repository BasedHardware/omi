//go:build seqsearch

package main

import (
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"slices"
	"testing"
	"time"

	"cloud.google.com/go/firestore"
	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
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
		Until: time.SeqReal().Add(time.Duration(*minutes * float64(time.Minute))), Log: func(line string) { fmt.Print(line) }}, w.run)
	fmt.Printf("seed %d: %d sequences and %d shrinking runs in %s, %d states, %d transitions, %d distinct failures\n", *seed,
		report.Runs, report.ShrinkRuns, report.Elapsed.Round(time.Second), report.States, report.Transitions, len(report.Failures))
	if report.Err != nil || len(report.Failures) > 0 {
		t.Fatalf("%d broken promises, tool error: %v", len(report.Failures), report.Err)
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
	w.revive(false) // a dead one's open transactions would hold up the others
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

// notes is the notes model with its queue: it answers wakes, and when sweep is set also the
// requests whose wake was lost, as the consumer's own sweep does.
func (w *world) notes(sweep bool) {
	w.net.mu.Lock()
	woken := w.net.woken
	w.net.woken = map[string]bool{}
	w.net.mu.Unlock()
	for _, request := range must(w.raw.Collection("sync_reprocess_outbox").Documents(w.base).GetAll()) {
		row := request.Data()
		id, _ := row["conversation_id"].(string)
		if row["dormant"] == true || id == "" || !sweep && !woken[request.Ref.ID] {
			continue
		}
		snap, err := w.doc(id).Get(w.base)
		if err != nil || snap.Data()["deleted"] == true {
			continue
		}
		w.noted[id] = w.card(snap).Tokens
		w.runs[id]++
		patch := map[string]any{"summary_output_present": true, "structured": map[string]any{"overview": "Synthetic notes."}}
		if user, _ := snap.Data()["user_title"].(string); user == "" {
			patch["structured"].(map[string]any)["title"] = "Synthetic title"
		}
		must(snap.Ref.Set(w.base, patch, firestore.MergeAll))
		must(request.Ref.Set(w.base, map[string]any{"dormant": true, "summary_seen": true, "due_at": nil, "dispatch": nil}, firestore.MergeAll))
	}
}

// card reads a conversation as an app would show it.
func (w *world) card(snap *firestore.DocumentSnapshot) seqsearch.Card {
	doc := snap.Data()
	c := seqsearch.Card{ID: snap.Ref.ID, People: map[string]string{}, Lines: map[string]string{}, Noted: w.noted[snap.Ref.ID], NoteRuns: w.runs[snap.Ref.ID]}
	notes, _ := doc["structured"].(map[string]any)
	c.Title, _ = notes["title"].(string)
	c.Busy = doc["status"] == "processing" || doc["status"] == "in_progress"
	stored := doc["transcript_segments"]
	if raw, ok := stored.([]byte); ok {
		stored = map[string]any{"base64": base64.StdEncoding.EncodeToString(raw)}
	}
	transcript := crypt.Transcript{Segments: must(json.Marshal(stored)), Compressed: doc["transcript_segments_compressed"] == true}
	for _, raw := range must(w.codec.Decode(uid, transcript)) {
		var line struct {
			ID, Text string
			Person   string `json:"person_id"`
		}
		json.Unmarshal(raw, &line)
		for _, token := range seqsearch.Tokens(line.Text) {
			c.Tokens = append(c.Tokens, token)
			c.People[token], c.Lines[token] = line.Person, line.ID
		}
	}
	if doc["v3_derived"] == true {
		c.Noted, c.Finished = c.Tokens, true // its builder writes the notes, which this tool does not read
	}
	return c
}

func (w *world) cards() (out []seqsearch.Card) {
	for _, snap := range must(w.doc("x").Parent.Documents(w.base).GetAll()) {
		if snap.Data()["deleted"] != true && (w.builder == nil || snap.Data()["recording"] != true) {
			out = append(out, w.card(snap))
		}
	}
	return out
}

func (w *world) view() seqsearch.View {
	v := seqsearch.View{Cards: w.cards(), Uploads: map[seqsearch.Piece]seqsearch.UploadState{}}
	for p, handle := range w.handles {
		code, out := w.edge(http.MethodGet, sessionStatusPath+handle, "", nil)
		failed, _ := out["failed_segments"].(float64)
		total, _ := out["total_segments"].(float64)
		state, _ := out["status"].(string)
		v.Uploads[p] = seqsearch.UploadState{Missing: code == http.StatusNotFound, Failed: failed > 0, Shared: total > 1,
			Busy: code == http.StatusOK && !slices.Contains([]string{"completed", "failed", "partial_failure"}, state)}
	}
	return v
}

func (w *world) edit(e seqsearch.Event) {
	p := seqsearch.Piece{Rec: e.Rec, N: e.Piece}
	card, token := seqsearch.Card{}, ""
	for _, c := range w.cards() { // the one that shows the piece's words
		for _, t := range c.Tokens {
			if t == p.Token() || t == p.LiveToken() {
				card, token = c, t
			}
		}
	}
	if token == "" {
		return
	}
	w.edits++
	request := convwrite.Request{Action: "title", ID: card.ID, Text: fmt.Sprintf("My title %d", w.edits)}
	if e.Op == seqsearch.Speaker {
		request = convwrite.Request{Action: "speaker", ID: card.ID, IDs: []string{card.Lines[token]}, Kind: "person_id", Value: fmt.Sprintf("person-%d", w.edits)}
	}
	_, err := w.people.Execute(w.base, w.caller, request)
	w.note("edit", err)
	switch {
	case err != nil: // the person was told that it did not work
	case e.Op == seqsearch.Title:
		w.m.Titles[card.ID] = request.Text
	default:
		w.m.People[token] = request.Value
	}
}
