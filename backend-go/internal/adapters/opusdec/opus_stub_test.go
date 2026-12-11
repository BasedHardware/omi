//go:build !cgo || !libopus

package opusdec_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
)

func TestOpusWithoutLibopusIsRefusedNotFaked(t *testing.T) {
	t.Parallel()
	if dec, err := opusdec.New("opus_fs320", 16000); !errors.Is(err, opusdec.ErrOpusUnavailable) || dec != nil {
		t.Fatalf("New: %v, %v", dec, err)
	}
	var o opusdec.Opus
	if got, err := o.Decode([]byte{1}, []byte{0xf8, 0xff, 0xfe}); !errors.Is(err, opusdec.ErrOpusUnavailable) || len(got) != 1 {
		t.Fatalf("Decode: %v, %v", got, err)
	}
	if err := o.Close(); err != nil {
		t.Fatal(err)
	}
	if opusdec.Version() != "" {
		t.Fatal("version without libopus")
	}
}
