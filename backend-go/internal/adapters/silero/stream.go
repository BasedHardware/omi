package silero

import "math"

// Stream is one session's VAD: the model's recurrent state and the 64-sample context, both
// zero at session sample 0 and carried across every window after, as local_vad.make_fresh_state
// and run_vad_window carry them for SpeechClock. Many streams share one Model.
//
// A stream belongs to one session and is not safe for concurrent use.
type Stream struct {
	model *Model
	io    tensors
}

// tensors are one stream's model inputs and outputs, passed to onnxruntime by address.
type tensors struct {
	// input is the model's input row: the context (the previous window's last 64 samples)
	// followed by the window being scored.
	input [ContextSamples + WindowSamples]float32
	state [StateLen]float32
	next  [StateLen]float32
	prob  float32
}

// NewStream starts a session's VAD with fresh state.
func (m *Model) NewStream() *Stream { return &Stream{model: m} }

// Prob scores one window. On any error the stream is left as it was, so the caller decides
// whether the session's VAD continues; SpeechClock stops scoring the session after one.
func (s *Stream) Prob(window []float32) (float32, error) {
	if len(window) != WindowSamples {
		return 0, ErrWindowSize
	}
	copy(s.io.input[ContextSamples:], window)
	if err := s.model.infer(&s.io); err != nil {
		return 0, err
	}
	p := s.io.prob
	if math.IsNaN(float64(p)) || p < 0 || p > 1 {
		return 0, ErrInvalidProbability
	}
	s.io.state = s.io.next
	copy(s.io.input[:ContextSamples], window[WindowSamples-ContextSamples:])
	return p, nil
}

// AppendProbs scores windows, a whole number of windows back to back (a Windows.Samples),
// and appends one probability per window to dst. It stops at the first error and returns
// the probabilities scored before it; the stream has advanced past exactly those windows.
func (s *Stream) AppendProbs(dst, windows []float32) ([]float32, error) {
	if len(windows)%WindowSamples != 0 {
		return dst, ErrWindowSize
	}
	for i := 0; i < len(windows); i += WindowSamples {
		p, err := s.Prob(windows[i : i+WindowSamples])
		if err != nil {
			return dst, err
		}
		dst = append(dst, p)
	}
	return dst, nil
}

// Speech is the window decision SpeechClock makes: strictly greater than Threshold.
func Speech(p float32) bool { return p > Threshold }
