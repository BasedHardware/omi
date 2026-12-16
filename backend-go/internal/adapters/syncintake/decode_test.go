package syncintake

import (
	"bytes"
	"context"
	"errors"
	"math"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
)

func TestStrictWAL(t *testing.T) {
	s := Store{Opus: func() (PacketDecoder, error) { return nil, errors.New("decoder unavailable") }}
	valid := []byte{2, 0, 0, 0, 33, 0}
	const name = "x_pcm16_16000_1800000000.bin"
	for _, raw := range [][]byte{nil, {1, 0, 0, 0, 0}, {0, 0, 0, 0}, {1, 0, 1, 0}, append(bytes.Clone(valid), 1), valid[:5]} {
		if _, err := s.samples(t.Context(), name, raw, maxPCM); !errors.Is(err, api.ErrDecodeFailed) {
			t.Fatalf("malformed frame %x: %v", raw, err)
		}
	}
	if _, err := s.samples(t.Context(), name, valid, 1); !errors.Is(err, api.ErrUnavailable) {
		t.Fatal("capacity is retryable")
	}
	if _, err := s.samples(t.Context(), "x_opus_1800000000.bin", valid, maxPCM); !errors.Is(err, api.ErrUnavailable) {
		t.Fatal("decoder outage was classified as bad audio")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := s.samples(ctx, name, valid, maxPCM); !errors.Is(err, api.ErrUnavailable) {
		t.Fatal("cancelled request consumed")
	}
}

func TestClockPacking(t *testing.T) {
	const n = "x_pcm16_16000_1800000000.bin"
	s := Store{}
	raw := []byte{2, 0, 0, 0, 32, 0}
	for _, tc := range []struct {
		offset float64
		chunks int
	}{{0, 2}, {30 + 1.0/sampleRate, 1}, {30 + 2.0/sampleRate, 2}} {
		clips, err := s.decode(t.Context(), []api.File{{Name: n, Timestamp: 10}, {Name: n, Timestamp: 10 + tc.offset}}, [][]byte{raw, raw})
		if err != nil || len(clips) != tc.chunks || !clips[0].Silent {
			t.Fatalf("offset %v: chunks=%d error=%v", tc.offset, len(clips), err)
		}
	}
}

func TestPinCohort(t *testing.T) {
	for _, pct := range []any{0.0, -1.0, 101.0, math.NaN(), math.Inf(1), "100", nil, 100.0} {
		ramp := row{"envs": row{"prod": row{"percents": row{"go-batch-bucket-percent": pct}}}}
		if inCohort(ramp, "owner", "prod") != (pct == 100.0) || inCohort(ramp, "owner", "dev") {
			t.Fatalf("percent %v", pct)
		}
	}
}

func TestOriginalOrder(t *testing.T) {
	a, b := api.File{Name: "a"}, api.File{Name: "b"}
	if !bytes.Equal(pack([]api.File{a, b}, [][]byte{{1}, {2}}), pack([]api.File{b, a}, [][]byte{{2}, {1}})) {
		t.Fatal("order changed original")
	}
}
