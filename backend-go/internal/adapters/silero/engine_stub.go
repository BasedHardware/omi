//go:build !cgo || !silero

package silero

import "errors"

type engine struct{}

func openEngine([]byte) (*engine, error) {
	return nil, errors.New("silero requires the cgo silero build tag")
}
func (*engine) close() {}
func (*engine) run(*[history + window]float32, *[256]float32) (float32, error) {
	return 0, errors.New("silero requires the cgo silero build tag")
}
