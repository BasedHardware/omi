package sessionstore

import "github.com/BasedHardware/omi/backend-go/internal/session"

// FlushError is a failed flush with the size of what it tried to publish. It
// carries only bounded categories and counts, never identifiers or text.
type FlushError struct {
	Kind, Protection string
	NeverFlushed     bool
	// Chunks and ResultBytes are the transcribed chunks read and their stored result size.
	Chunks, ResultBytes int
	// Lag is how many session revisions the conversation is behind.
	Lag int64
	Err error
}

func (e *FlushError) Error() string { return e.Err.Error() }

func (e *FlushError) Unwrap() error { return e.Err }

// Do not pass through unchecked values from a stored session to a log.
func flushStats(row session.Session) FlushError {
	kind, known := row.Kind.Normalize()
	if !known {
		kind = "unknown"
	}
	protection := row.Protection
	if protection != "enhanced" && protection != "standard" {
		protection = "unknown"
	}
	return FlushError{Kind: string(kind), Protection: protection, NeverFlushed: row.Flushed == 0, Lag: row.Revision - row.Flushed}
}
