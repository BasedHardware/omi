package sessionstore

// FlushError is a failed flush with the size of what it tried to publish. It
// carries counts only, never identifiers or text.
type FlushError struct {
	// Chunks and ResultBytes are the transcribed chunks read and their stored result size.
	Chunks, ResultBytes int
	// Lag is how many session revisions the conversation is behind.
	Lag int64
	Err error
}

func (e *FlushError) Error() string { return e.Err.Error() }

func (e *FlushError) Unwrap() error { return e.Err }
