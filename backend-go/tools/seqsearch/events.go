// Package seqsearch generates orders of ordinary recording events, checks plain promises
// about what a person can see afterwards, and shrinks a failing order to its shortest replay.
// It holds data and pure functions only. testdata/driver applies the events to the real worker.
package seqsearch

import (
	"cmp"
	"fmt"
	"math/rand/v2"
	"slices"
	"strings"
)

// Lane is how a recording's audio reaches the service.
type Lane string

// The three ways audio arrives.
const (
	Phone  Lane = "phone"  // uploaded later by a phone, naming no conversation
	Live   Lane = "live"   // streamed, with provisional words, then uploaded by the phone
	Native Lane = "native" // streamed, then sealed by the server
)

// Recording is one fixed recording of the synthetic owner. Starts are seconds after the
// first one. Recordings 0 and 1 overlap on two devices; 2 and 3 are hours away.
type Recording struct {
	Lane   Lane
	Device string
	Start  int
}

// Recordings is the whole world a sequence can touch.
var Recordings = []Recording{
	{Phone, "ios_00000001", 0},
	{Live, "ios_00000002", 10},
	{Native, "ios_00000003", 3 * 3600},
	{Phone, "ios_00000001", 6 * 3600},
}

const (
	// Pieces is how many pieces each recording has.
	Pieces = 4
	// PieceSeconds is how long a piece is.
	PieceSeconds = 3
)

// Piece is one piece of a recording.
type Piece struct{ Rec, N int }

// All is every piece there is, in order.
var All = func() (out []Piece) {
	for rec := range Recordings {
		for n := range Pieces {
			out = append(out, Piece{rec, n})
		}
	}
	return out
}()

// Offset is a piece's start inside its recording. The last piece of a phone upload follows
// a silence of more than two minutes.
func (p Piece) Offset() int {
	if Recordings[p.Rec].Lane == Phone && p.N == Pieces-1 {
		return 30*p.N + 200
	}
	return 30 * p.N
}

// Silent reports the one piece that holds no sound.
func (p Piece) Silent() bool { return p == Piece{0, 2} }

// Token is the unique word the transcriber hears in a piece.
func (p Piece) Token() string { return fmt.Sprintf("rec%dpiece%dq", p.Rec, p.N) }

// LiveToken is the unique provisional word the live transcriber wrote for a piece.
func (p Piece) LiveToken() string { return fmt.Sprintf("live%dpiece%dq", p.Rec, p.N) }

// Say puts a token into a sentence. The live and the final transcriber hear nearly the same
// words, and the card builder recognizes a repeated line by that.
func Say(token string) string {
	return "we agreed to meet at the harbor before the second ferry leaves with " + token
}

// Op names an event.
type Op string

// Every event. To add one, add it here, to ops below, to the driver's switch and, if a
// person can see its effect, to Model.
const (
	Upload  Op = "up"      // Arg: route. N: how many consecutive pieces share the request
	Hear    Op = "hear"    // Arg: what the transcriber does with the piece next time
	Close   Op = "close"   // the recording ends
	GPU     Op = "gpu"     // the GPU pulls and reports
	Vendor  Op = "vendor"  // one paid vendor pass
	Pass    Op = "pass"    // Arg: one worker pass
	Notes   Op = "notes"   // the notes model answers due requests
	Title   Op = "title"   // the person renames the conversation that shows the piece
	Speaker Op = "speaker" // the person names who spoke the piece
	Tick    Op = "tick"    // Arg: duration
	Idle    Op = "idle"    // Arg: duration. Time passes and the worker does all that is due
	Restart Op = "restart" // a new worker replaces an idle one
	Crash   Op = "crash"   // Arg: db-side. N: which commit. The worker dies there
	Lose    Op = "lose"    // like Crash, but only that write fails and the worker lives on
)

// Transcriber behaviors for Hear.
const (
	HearWords  = "words"
	HearEmpty  = "empty"  // speech measured, no words
	HearFail   = "fail"   // an error
	HearLost   = "lost"   // took the piece, never answered
	HearTwice  = "twice"  // reports the same result twice
	HearLate   = "late"   // reports on the next pull, after whatever happens in between
	HearBroken = "broken" // fails every time from now on
)

type opSpec struct {
	op     Op
	weight int
	args   []string
	ranged bool // uses Rec and Piece
	maxN   int
}

var commits = []string{"pg-before", "pg-after", "fs-before", "fs-after"}

var ops = []opSpec{
	{Upload, 26, []string{"gpu", "gpu", "modulate", "soniox"}, true, 3},
	{Hear, 9, []string{HearEmpty, HearFail, HearLost, HearTwice, HearLate, HearBroken}, true, 1},
	{Close, 5, nil, true, 1},
	{GPU, 10, nil, false, 1},
	{Vendor, 6, nil, false, 1},
	{Pass, 14, PassNames, false, 1},
	{Notes, 4, nil, false, 1},
	{Title, 7, nil, true, 1},
	{Speaker, 7, nil, true, 1},
	{Tick, 14, []string{"11s", "61s", "3m", "7m", "11m", "31m", "25h"}, false, 1},
	{Idle, 14, []string{"61s", "11m", "61m", "25h"}, false, 1},
	{Restart, 2, nil, false, 1},
	{Crash, 5, commits, false, 5},
	{Lose, 5, commits, false, 5},
}

// deck holds every event as often as it weighs.
var deck = func() (out []opSpec) {
	for _, s := range ops {
		out = append(out, slices.Repeat([]opSpec{s}, s.weight)...)
	}
	return out
}()

// PassNames are the worker's periodic passes. The driver maps each to the real function.
var PassNames = []string{"publish", "publish", "publish", "summary", "summary", "promote", "expire", "reopen"}

// Event is one step. Unused fields are zero.
type Event struct {
	Op         Op
	Rec, Piece int
	N          int
	Arg        string
}

func (e Event) String() string {
	return fmt.Sprintf("%s:%d:%d:%d:%s", e.Op, e.Rec, e.Piece, e.N, cmp.Or(e.Arg, "-"))
}

// Format writes a sequence on one line.
func Format(events []Event) string {
	words := make([]string, len(events))
	for i, e := range events {
		words[i] = e.String()
	}
	return strings.Join(words, " ")
}

// Parse reads what Format wrote.
func Parse(line string) (out []Event, err error) {
	for word := range strings.FieldsSeq(line) {
		var e Event
		text := strings.ReplaceAll(word, ":", " ")
		if n, _ := fmt.Sscan(text, &e.Op, &e.Rec, &e.Piece, &e.N, &e.Arg); n != 5 || !e.valid() {
			return nil, fmt.Errorf("event %q: want op:rec:piece:n:arg with known values", word)
		}
		e.Arg = strings.TrimPrefix(e.Arg, "-")
		out = append(out, e)
	}
	return out, nil
}

func (e Event) valid() bool {
	i := slices.IndexFunc(ops, func(s opSpec) bool { return s.op == e.Op })
	if i < 0 || e.N < 0 || !slices.Contains(All, Piece{e.Rec, e.Piece}) {
		return false
	}
	return len(ops[i].args) == 0 || slices.Contains(ops[i].args, e.Arg)
}

// generator makes sequences. Each stays near few recordings, where orders matter.
type generator struct{ rng *rand.Rand }

func (g generator) event(recs []int) Event {
	s := deck[g.rng.IntN(len(deck))]
	e := Event{Op: s.op}
	if s.ranged {
		e.Rec = recs[g.rng.IntN(len(recs))]
	}
	if s.ranged && s.op != Close {
		e.Piece = g.rng.IntN(Pieces)
	}
	if s.maxN > 1 {
		e.N = 1 + g.rng.IntN(s.maxN)
	}
	if s.op == Upload && g.rng.IntN(3) > 0 {
		e.N = 1
	}
	if len(s.args) > 0 {
		e.Arg = s.args[g.rng.IntN(len(s.args))]
	}
	return e
}

func (g generator) fresh(length int) []Event {
	recs := g.rng.Perm(len(Recordings))[:1+g.rng.IntN(3)]
	out := make([]Event, 1+g.rng.IntN(length))
	for i := range out {
		out[i] = g.event(recs)
	}
	return out
}

// mutate edits a sequence that reached something new.
func (g generator) mutate(from []Event, length int) []Event {
	out := slices.Clone(from)
	recs := []int{g.rng.IntN(len(Recordings))}
	for _, e := range from {
		if e.Op == Upload {
			recs = append(recs, e.Rec)
		}
	}
	for range 1 + g.rng.IntN(4) {
		at := g.rng.IntN(len(out) + 1)
		switch kind := g.rng.IntN(5); {
		case kind <= 1 || len(out) < 2 || at == len(out):
			out = slices.Insert(out, at, g.event(recs))
		case kind == 2:
			out = slices.Delete(out, at, at+1)
		case kind == 3: // a repeat
			out = slices.Insert(out, g.rng.IntN(len(out)+1), out[at])
		default: // a different order
			other := g.rng.IntN(len(out))
			out[at], out[other] = out[other], out[at]
		}
	}
	return out[:min(len(out), length)]
}
