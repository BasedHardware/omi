// Package seqsearch generates orders of ordinary recording events, checks plain promises
// about what a person can see afterwards, and shrinks a failing order to its shortest replay.
// It holds data and pure functions only. driver/ applies the events to the real worker.
package seqsearch

import (
	"fmt"
	"math/rand/v2"
	"slices"
	"strconv"
	"strings"
	"time"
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

// Offset is a piece's start inside its recording. The last piece of a phone upload follows
// a silence of more than two minutes.
func Offset(rec, piece int) int {
	if Recordings[rec].Lane == Phone && piece == Pieces-1 {
		return 30*piece + 200
	}
	return 30 * piece
}

// Silent reports the one piece that holds no sound.
func Silent(rec, piece int) bool { return rec == 0 && piece == 2 }

// Token is the unique word the transcriber hears in a piece.
func Token(rec, piece int) string { return fmt.Sprintf("rec%dpiece%dq", rec, piece) }

// LiveToken is the unique provisional word the live transcriber wrote for a piece.
func LiveToken(rec, piece int) string { return fmt.Sprintf("live%dpiece%dq", rec, piece) }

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
	{Title, 4, nil, true, 1},
	{Speaker, 4, nil, true, 1},
	{Tick, 14, []string{"11s", "61s", "3m", "7m", "11m", "31m", "25h"}, false, 1},
	{Restart, 2, nil, false, 1},
	{Crash, 5, commits, false, 5},
	{Lose, 5, commits, false, 5},
}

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
	arg := e.Arg
	if arg == "" {
		arg = "-"
	}
	return fmt.Sprintf("%s:%d:%d:%d:%s", e.Op, e.Rec, e.Piece, e.N, arg)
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
func Parse(line string) ([]Event, error) {
	var out []Event
	for word := range strings.FieldsSeq(line) {
		parts := strings.Split(word, ":")
		if len(parts) != 5 {
			return nil, fmt.Errorf("event %q: want op:rec:piece:n:arg", word)
		}
		var n [3]int
		for i := range n {
			v, err := strconv.Atoi(parts[i+1])
			if err != nil {
				return nil, fmt.Errorf("event %q: %w", word, err)
			}
			n[i] = v
		}
		e := Event{Op: Op(parts[0]), Rec: n[0], Piece: n[1], N: n[2], Arg: strings.TrimPrefix(parts[4], "-")}
		if err := e.check(); err != nil {
			return nil, fmt.Errorf("event %q: %w", word, err)
		}
		out = append(out, e)
	}
	return out, nil
}

func (e Event) check() error {
	i := slices.IndexFunc(ops, func(s opSpec) bool { return s.op == e.Op })
	if i < 0 || e.Rec < 0 || e.Rec >= len(Recordings) || e.Piece < 0 || e.Piece >= Pieces || e.N < 0 {
		return fmt.Errorf("unknown event or number out of range")
	}
	if e.Op == Tick {
		_, err := time.ParseDuration(e.Arg)
		return err
	}
	if len(ops[i].args) > 0 && !slices.Contains(ops[i].args, e.Arg) && e.Arg != HearWords {
		return fmt.Errorf("unknown argument")
	}
	return nil
}

// generator makes sequences. recent keeps a sequence near few recordings, where orders matter.
type generator struct{ rng *rand.Rand }

func (g generator) event(recs []int) Event {
	total := 0
	for _, s := range ops {
		total += s.weight
	}
	pick := g.rng.IntN(total)
	for _, s := range ops {
		if pick -= s.weight; pick >= 0 {
			continue
		}
		e := Event{Op: s.op}
		if s.ranged {
			e.Rec, e.Piece = recs[g.rng.IntN(len(recs))], g.rng.IntN(Pieces)
		}
		if s.op == Close {
			e.Piece = 0
		}
		if s.maxN > 1 {
			e.N = 1 + g.rng.IntN(s.maxN)
			if s.op == Upload && g.rng.IntN(3) > 0 {
				e.N = 1
			}
		}
		if len(s.args) > 0 {
			e.Arg = s.args[g.rng.IntN(len(s.args))]
		}
		return e
	}
	panic("unreachable")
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
