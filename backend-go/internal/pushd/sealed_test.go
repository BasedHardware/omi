package pushd

import (
	"errors"
	"testing"
)

// Until lane L1 lands, no window can be sealed, and the zero SealedWindow, the only one a
// caller can make without Seal, is a window the writer refuses.
func TestSealRefusesUntilPortedAndTheZeroValueIsInvalid(t *testing.T) {
	t.Parallel()
	w := Window{SampleRate: 16000, SourceRoot: "root", PCM: []byte{0, 0}, Frames: []CustodyFrame{{Samples: 1}}}
	if err := w.Validate(); err != nil {
		t.Fatalf("fixture window invalid: %v", err)
	}
	if _, err := Seal(w); !errors.Is(err, ErrSealNotPorted) {
		t.Fatalf("Seal = %v, want ErrSealNotPorted", err)
	}
	if err := (SealedWindow{}).Window().Validate(); !errors.Is(err, ErrCustodyWindow) {
		t.Fatalf("zero SealedWindow validates: %v", err)
	}
}
