// Package rules folds durable observations. A deadline is a reminder, never evidence.
package rules

import "time"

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

// Next ignores replay, older observations and progress already superseded by
// words. A late piece can reopen publication, but never resurrect an erasure.
func Next(r Row, f Fact, now time.Time) Row {
	if !f.State.Valid() || r.State == Erased || f.At.IsZero() || f.AudioBytes < 0 || f.PartsRev < 0 || f.WordsRev < 0 {
		return r
	}
	// Document ID order is unrelated to commit time. Recover an older open's
	// origin without regressing publication or extending the deadline.
	if f.State == Open && f.Origin != "" && (r.Origin == "" || r.Origin == OriginID(r.Span)) {
		r.Origin = f.Origin
	}
	if !canAdvance(r, f) {
		return r
	}
	if f.State == WordsSaved || f.State == Visible {
		r.WordsRev = f.WordsRev
	}
	if f.State == Visible {
		r.ShownRev = r.WordsRev
	}
	if f.CaptureEnd > f.CaptureStart {
		r.CaptureStart, r.CaptureEnd = f.CaptureStart, f.CaptureEnd
	}
	if f.Origin != "" {
		r.Origin = f.Origin
	}
	if f.Session != "" {
		r.Session = f.Session
	}
	if f.Engine == "go" || f.Engine == "python" {
		r.Engine = f.Engine
	}
	r.AudioBytes = max(r.AudioBytes, f.AudioBytes)
	r.PartsRev = max(r.PartsRev, f.PartsRev)
	r.Reason = ""
	if f.State == Failed {
		r.Reason = "processing_failed"
	}
	if !f.State.Pending() {
		r.DeadlineAt = time.Time{}
	} else if r.State != f.State || r.DeadlineAt.IsZero() {
		r.DeadlineAt = now.Add(10 * time.Minute)
	}
	r.State = f.State
	r.ObservedAt = f.At
	return r
}

func canAdvance(r Row, f Fact) bool {
	if f.State != Erased && !f.At.After(r.ObservedAt) {
		return false
	}
	switch f.State {
	case Open:
		return r.State == "" || f.Engine == "go" && r.WordsRev == 0 && (r.State == Sealed || r.State == Open && r.Engine != "go")
	case Sealed:
		return r.WordsRev == 0 && r.State != Held && r.State != Transcribing
	case Transcribing, Held, Silent, Failed:
		return r.WordsRev == 0
	case NoAudio:
		return r.AudioBytes == 0 && f.AudioBytes == 0 && r.WordsRev == 0
	case WordsSaved, Visible:
		return f.WordsRev > 0 && f.WordsRev >= r.WordsRev && (f.State == Visible || f.WordsRev != r.ShownRev)
	case Erased:
		return true
	}
	return false
}
