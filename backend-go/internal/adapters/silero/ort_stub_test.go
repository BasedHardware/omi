//go:build !cgo || !onnxruntime

package silero_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
)

func TestWithoutOnnxruntimeScoringIsRefusedNotFaked(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	model, err := silero.ReadModel(modelPath(t, m))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := silero.NewModel(model); !errors.Is(err, silero.ErrVADUnavailable) {
		t.Fatalf("NewModel: got %v, want ErrVADUnavailable", err)
	}
	s := (&silero.Model{}).NewStream()
	if _, err := s.Prob(make([]float32, silero.WindowSamples)); !errors.Is(err, silero.ErrVADUnavailable) {
		t.Fatalf("Prob: got %v, want ErrVADUnavailable", err)
	}
	if silero.Version() != "" {
		t.Fatalf("Version %q without onnxruntime", silero.Version())
	}
}
