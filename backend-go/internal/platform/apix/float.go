package apix

import (
	"bytes"
	"encoding/json"
	"time"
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

// unixSeconds is t as Python's time.time() reports it: whole seconds plus the fraction.
func unixSeconds(t time.Time) float64 {
	return float64(t.Unix()) + float64(t.Nanosecond())/float64(time.Second)
}
