//go:build !cgo || !onnxruntime

package silero

// Model is the onnxruntime session; this build has none. See ort_cgo.go.
type Model struct{}

// NewModel returns ErrVADUnavailable: build with cgo and the tag onnxruntime to score.
func NewModel([]byte) (*Model, error) { return nil, ErrVADUnavailable }

func (*Model) infer(*tensors) error { return ErrVADUnavailable }

// Close does nothing.
func (*Model) Close() error { return nil }

// Version is empty without onnxruntime.
func Version() string { return "" }
