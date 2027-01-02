// Package rules folds durable observations. A deadline is a reminder, never evidence.
package rules

import (
	"cmp"
	"slices"
	"time"
)

// OwnerID is the authenticated tenant.
type OwnerID string

// OriginID is the capture that produced the span.
type OriginID string

// SpanID is the recording identity within an owner.
type SpanID string

// FactID is the identity of an immutable outbox entry.
type FactID string

// State is one durable lifecycle checkpoint.
type State string

// The recording states match migration 028.
const (
	Open         State = "open"
	Sealed       State = "sealed"
	Transcribing State = "transcribing"
	Held         State = "held"
	WordsSaved   State = "words_saved"
	Visible      State = "visible"
	Silent       State = "silent"
	NoAudio      State = "no_audio"
	Failed       State = "failed"
	Erased       State = "erased"
)

// Row is the current projection of a single recording.
type Row struct {
	Owner                                    OwnerID
	Origin                                   OriginID
	Span                                     SpanID
	Conversation, Session, Engine            string
	State                                    State
	CaptureStart, CaptureEnd                 float64
	OwnerRetries                             int
	AudioBytes, PartsRev, WordsRev, ShownRev int64
	Reason                                   string
	ObservedAt, DeadlineAt                   time.Time
}

// Fact describes a durable checkpoint, not a command to perform the work.
// Firestore supplies its commit time. A session supplies its own publication time.
type Fact struct {
	ID                             FactID
	State                          State
	At                             time.Time
	Origin                         OriginID
	CaptureStart, CaptureEnd       float64
	Session, Engine                string
	AudioBytes, PartsRev, WordsRev int64
}

// Valid reports membership in the closed set.
func (s State) Valid() bool {
	switch s {
	case Open, Sealed, Transcribing, Held, WordsSaved, Visible, Silent, NoAudio, Failed, Erased:
		return true
	}
	return false
}

// Pending identifies states with a deadline.
func (s State) Pending() bool {
	switch s {
	case Open, Sealed, Transcribing, Held, WordsSaved:
		return true
	case Visible, Silent, NoAudio, Failed, Erased:
		return false
	}
	return false
}

// Next joins one observation into the projection. Every field is a maximum over
// the facts seen so far, so any delivery order, and any replay, gives the same Row:
//
//   - Erasure is final and keeps only the identity.
//   - Published words outrank everything before them. The higher revision wins,
//     whatever its commit time.
//   - Before words, the newest checkpoint wins. A newer seal therefore reopens a
//     failed or silent recording, and also replaces one being transcribed.
//   - A Go open can report a late frame and competes by commit time. Other
//     opens are only starting points.
//
// The deadline follows the winning observation. No clock is read here.
func Next(r Row, f Fact) Row {
	if !f.valid() || r.State == Erased && f.State != Erased {
		return r
	}
	if f.State == Erased {
		return erase(r, f)
	}
	before := r
	r.Origin = joinOrigin(r, f.Origin)
	r = joinCapture(r, f)
	r.AudioBytes = max(r.AudioBytes, f.AudioBytes)
	if f.State == Visible {
		r.ShownRev = max(r.ShownRev, f.WordsRev)
	}
	// Audio disproves a claim that there was none. The recording still needs words.
	if r.State == NoAudio && r.AudioBytes > 0 {
		r.State = Sealed
	}
	if f.State == NoAudio && r.AudioBytes > 0 {
		f.State = Sealed
	}
	if supersedes(r, f) {
		r.State, r.ObservedAt, r.Engine = f.State, f.At, f.engine()
		if f.State.words() {
			r.WordsRev = f.WordsRev
		}
	}
	if r.State != before.State || !r.ObservedAt.Equal(before.ObservedAt) {
		r = settle(r)
	}
	return r
}

// erase keeps the first erasure and none of the content.
func erase(r Row, f Fact) Row {
	if r.State == Erased && cmp.Or(f.At.Compare(r.ObservedAt), cmp.Compare(f.engine(), r.Engine)) >= 0 {
		return r
	}
	return Row{Owner: r.Owner, Span: r.Span, Origin: OriginID(r.Span), Conversation: r.Conversation,
		OwnerRetries: r.OwnerRetries, Engine: f.engine(), State: Erased, ObservedAt: f.At}
}

// settle derives the fields that depend only on the winning checkpoint.
func settle(r Row) Row {
	r.Reason, r.DeadlineAt = "", time.Time{}
	if r.State == Failed {
		r.Reason = "processing_failed"
	}
	if r.State.Pending() {
		r.DeadlineAt = r.ObservedAt.Add(10 * time.Minute)
	}
	return r
}

func (f Fact) valid() bool {
	return f.State.Valid() && !f.At.IsZero() && f.AudioBytes >= 0 && f.PartsRev >= 0 && f.WordsRev >= 0 &&
		(f.WordsRev > 0 || !f.State.words())
}

func (f Fact) engine() string {
	if f.Engine == "go" {
		return "go"
	}
	return "python"
}

func (s State) words() bool { return s == WordsSaved || s == Visible }

// rank breaks ties between checkpoints with the same commit time. Keep Sealed and
// NoAudio adjacent, because audio turns the second into the first.
func (s State) rank() int {
	return slices.Index([]State{Open, Sealed, NoAudio, Transcribing, Held, Silent, Failed, WordsSaved, Visible}, s)
}

func (s State) phase(engine string) int {
	switch {
	case s == "":
		return 0
	case s == Open && engine != "go":
		return 1
	case !s.words():
		return 2
	}
	return 3
}

// supersedes is a total order over checkpoints.
func supersedes(r Row, f Fact) bool {
	if order := cmp.Compare(f.State.phase(f.Engine), r.State.phase(r.Engine)); order != 0 {
		return order > 0
	}
	at, engine, rank := f.At.Compare(r.ObservedAt), cmp.Compare(f.engine(), r.Engine), cmp.Compare(f.State.rank(), r.State.rank())
	if f.State.words() {
		return cmp.Or(cmp.Compare(f.WordsRev, r.WordsRev), rank, at, engine) > 0
	}
	return cmp.Or(at, engine, rank) > 0
}

// joinOrigin prefers a real origin to the span's own ID. Two origins carry no
// revision to order them, so the smaller ID wins.
func joinOrigin(r Row, origin OriginID) OriginID {
	known := func(o OriginID) bool { return o != "" && o != OriginID(r.Span) }
	if known(origin) && (!known(r.Origin) || origin < r.Origin) {
		return origin
	}
	return r.Origin
}

// joinCapture keeps the session's identity and bounds from its highest revision.
func joinCapture(r Row, f Fact) Row {
	if !(f.CaptureEnd > f.CaptureStart) {
		f.CaptureStart, f.CaptureEnd = 0, 0
	}
	if cmp.Or(cmp.Compare(f.PartsRev, r.PartsRev), cmp.Compare(f.Session, r.Session),
		cmp.Compare(f.CaptureEnd, r.CaptureEnd), cmp.Compare(r.CaptureStart, f.CaptureStart)) > 0 {
		r.PartsRev, r.Session, r.CaptureStart, r.CaptureEnd = f.PartsRev, f.Session, f.CaptureStart, f.CaptureEnd
	}
	return r
}
