package apix

import (
	"bytes"
	"encoding/json"
)

// Float preserves the JSON float type used by FastAPI for whole-valued measurements.
type Float float64

// MarshalJSON keeps encoding/json's finite-number checks and shortest round trip.
func (f Float) MarshalJSON() ([]byte, error) {
	b, err := json.Marshal(float64(f))
	if err == nil && !bytes.ContainsAny(b, ".eE") {
		b = append(b, '.', '0')
	}
	return b, err
}
