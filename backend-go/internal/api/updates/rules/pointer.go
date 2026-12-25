package rules

import (
	"strconv"
	"time"
)

// Pointer is a channel pointer: which immutable manifest a platform's channel serves.
type Pointer struct {
	Platform    Platform
	Channel     Channel
	ReleaseID   string
	Version     string
	BuildNumber int64
	Generation  int64
	UpdatedAt   time.Time
}

// Generation reads a stored generation or build: a non-negative integer, or its decimal
// text. A missing generation is 0.
func Generation(value any) (int64, bool) {
	if value == nil {
		return 0, true
	}
	if n, ok := asInt(value); ok {
		return n, n >= 0
	}
	text, ok := value.(string)
	if !ok || text == "" || asciiDigits(text) != len(text) {
		return 0, false
	}
	n, err := strconv.ParseInt(text, 10, 64)
	return n, err == nil
}
