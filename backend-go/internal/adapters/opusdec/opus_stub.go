//go:build !cgo || !libopus

package opusdec

// Opus is the libopus decoder; this build has none. See opus_cgo.go.
type Opus struct{}

// NewOpus returns ErrOpusUnavailable: build with cgo and the tag libopus for libopus.
func NewOpus(int) (*Opus, error) { return nil, ErrOpusUnavailable }

// Decode returns ErrOpusUnavailable.
func (*Opus) Decode(dst, _ []byte) ([]byte, error) { return dst, ErrOpusUnavailable }

// Close does nothing.
func (*Opus) Close() error { return nil }

// Version is empty without libopus.
func Version() string { return "" }
