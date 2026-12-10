// Package silero runs the Silero VAD model the Python listen path uses, on the same model
// file, with the same framing, normalization and per-session recurrent state as
// backend/utils/stt/local_vad.py and SpeechClock. The model runs through onnxruntime's C API
// (ort_cgo.go, build tags cgo and onnxruntime); every other build gets ort_stub.go, which
// refuses to score rather than guess.
package silero

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
)

const (
	// SampleRate is the only rate the model scores: local_vad.VAD_SAMPLE_RATE.
	SampleRate = 16000
	// WindowSamples is one scored window, 32 ms: local_vad.VAD_WINDOW_SAMPLES.
	WindowSamples = 512
	// ContextSamples is the tail of the previous window prepended to each one:
	// local_vad.VAD_CONTEXT_SAMPLES. A fresh stream starts with zeros.
	ContextSamples = 64
	// StateLen is the recurrent state, shape (2, 1, 128): local_vad._STATE_SHAPE.
	StateLen = 2 * 1 * 128
	// Threshold is the speech decision SpeechClock and sync segmentation use: a window is
	// speech when its probability is strictly greater.
	Threshold = 0.5
	// ModelSHA256 pins backend/utils/stt/assets/silero_vad.onnx (Silero VAD v6, opset 16).
	// A model with any other digest is refused, so Go and Python never score with different
	// weights.
	ModelSHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
	// maxModelBytes bounds ReadModel: the pinned model is 2,327,524 bytes.
	maxModelBytes = 8 << 20
)

var (
	// ErrVADUnavailable is returned by every scoring call in a build without onnxruntime.
	ErrVADUnavailable = errors.New("silero: built without onnxruntime (needs cgo and -tags onnxruntime)")
	// ErrClosed is returned when a stream's model has been closed.
	ErrClosed = errors.New("silero: model closed")
	// ErrWindowSize is returned for a window that is not WindowSamples long.
	ErrWindowSize = errors.New("silero: a window is exactly 512 samples")
	// ErrInvalidProbability is returned when the model yields a probability that is not a
	// finite number in [0, 1]. SpeechClock treats it as a model failure, and so must callers.
	ErrInvalidProbability = errors.New("silero: model returned an invalid probability")
	// ErrModelTooLarge is returned by ReadModel for a file larger than any Silero model.
	ErrModelTooLarge = errors.New("silero: model file too large")
)

// ChecksumError is a model whose sha256 is not ModelSHA256.
type ChecksumError struct {
	Got string
}

func (e *ChecksumError) Error() string {
	return fmt.Sprintf("silero: model sha256 %s, want %s", e.Got, ModelSHA256)
}

// VerifyModelBytes returns *ChecksumError unless b is the pinned model.
func VerifyModelBytes(b []byte) error {
	sum := sha256.Sum256(b)
	if got := hex.EncodeToString(sum[:]); got != ModelSHA256 {
		return &ChecksumError{Got: got}
	}
	return nil
}

// ReadModel reads the model at path and verifies it. The bytes returned are the ones that
// were verified, so a caller that loads them cannot load a file swapped in after the check.
func ReadModel(path string) ([]byte, error) {
	f, err := os.Open(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("silero: open model: %w", err)
	}
	b, readErr := io.ReadAll(io.LimitReader(f, maxModelBytes+1))
	if err := errors.Join(readErr, f.Close()); err != nil {
		return nil, fmt.Errorf("silero: read model: %w", err)
	}
	if len(b) > maxModelBytes {
		return nil, ErrModelTooLarge
	}
	if err := VerifyModelBytes(b); err != nil {
		return nil, err
	}
	return b, nil
}

// VerifyModelChecksum returns nil when the file at path is the pinned model.
func VerifyModelChecksum(path string) error {
	_, err := ReadModel(path)
	return err
}
