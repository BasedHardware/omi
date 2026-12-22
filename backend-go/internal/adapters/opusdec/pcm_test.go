package opusdec_test

import (
	"bytes"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
)

func TestPCM8MatchesPythonAudioopByteForByte(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	seen := 0
	for _, c := range loadCases(t, m) {
		if c.DecoderCodec != opusdec.CodecPCM8 {
			continue
		}
		dec, err := opusdec.New(c.Codec, c.SampleRate)
		if err != nil {
			t.Fatal(err)
		}
		for i, f := range c.Frames {
			got, err := dec.Decode(nil, f.In)
			if err != nil || !bytes.Equal(got, f.Out) {
				t.Fatalf("%s frame %d: got % x (%v), want % x", c.Name, i, got, err, f.Out)
			}
			seen++
		}
	}
	if seen == 0 {
		t.Fatal("no pcm8 fixture frames")
	}
}

func TestPCM8EdgeValues(t *testing.T) {
	t.Parallel()
	// audioop.bias(-128) wraps the unsigned byte to signed; lin2lin puts it in the high byte.
	got := opusdec.AppendPCM8([]byte{0xaa}, []byte{0x00, 0x7f, 0x80, 0xff})
	want := []byte{0xaa, 0x00, 0x80, 0x00, 0xff, 0x00, 0x00, 0x00, 0x7f}
	if !bytes.Equal(got, want) {
		t.Fatalf("got % x, want % x", got, want)
	}
	if out := opusdec.AppendPCM8(nil, nil); len(out) != 0 {
		t.Fatalf("empty frame decoded to % x", out)
	}
}

func TestPCM8OverwritesReusedCapacity(t *testing.T) {
	t.Parallel()
	buf := bytes.Repeat([]byte{0xee}, 8)[:0]
	got := opusdec.AppendPCM8(buf, []byte{0x80, 0x81})
	if want := []byte{0x00, 0x00, 0x00, 0x01}; !bytes.Equal(got, want) {
		t.Fatalf("got % x, want % x: stale bytes in a reused buffer leaked into the low byte", got, want)
	}
}

func TestPCM16PassesBytesThroughAndOnlyReportsOddLength(t *testing.T) {
	t.Parallel()
	dec, err := opusdec.New("pcm16", 16000)
	if err != nil {
		t.Fatal(err)
	}
	for _, frame := range [][]byte{{0x01, 0x02, 0x03, 0x04}, {0x01, 0x02, 0x03}} {
		got, err := dec.Decode([]byte{0x09}, frame)
		if err != nil || !bytes.Equal(got, append([]byte{0x09}, frame...)) {
			t.Fatalf("frame % x: got % x (%v)", frame, got, err)
		}
	}
	if err := opusdec.ValidatePCM16([]byte{1, 2}); err != nil {
		t.Fatal(err)
	}
	if err := opusdec.ValidatePCM16([]byte{1, 2, 3}); !errors.Is(err, opusdec.ErrUnalignedPCM16) {
		t.Fatalf("odd frame: %v", err)
	}
	if err := dec.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestNormalizeCodecFrameMatchesPython(t *testing.T) {
	t.Parallel()
	for _, want := range loadManifest(t).CodecFrames {
		got := opusdec.NormalizeCodecFrame(want.Codec)
		if got.Codec != want.DecoderCodec || got.LC3ChunkSize != want.LC3ChunkSize ||
			got.LC3FrameDurationUS != want.LC3FrameDurationUS {
			t.Errorf("%q: got %+v, want %+v", want.Codec, got, want)
		}
	}
}

func TestDecodeCapacityMatchesPython(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	for _, want := range m.Capacity {
		if got := opusdec.DecodeCapacity(want.SampleRate); got != want.Samples {
			t.Errorf("rate %d: got %d, want %d", want.SampleRate, got, want.Samples)
		}
	}
	_, cases := opusCases(t)
	for _, c := range cases {
		if got := opusdec.DecodeCapacity(c.SampleRate); got != c.Capacity {
			t.Errorf("%s: capacity %d, fixture %d", c.Name, got, c.Capacity)
		}
		if got := opusdec.NormalizeCodecFrame(c.Codec).Codec; got != c.DecoderCodec {
			t.Errorf("%s: %q normalises to %q, fixture %q", c.Name, c.Codec, got, c.DecoderCodec)
		}
	}
}

func TestNewRefusesCodecsTheEdgeDoesNotDecode(t *testing.T) {
	t.Parallel()
	for _, codec := range []string{"aac", "lc3", "lc3_fs1030", "", "OPUS"} {
		if dec, err := opusdec.New(codec, 16000); !errors.Is(err, opusdec.ErrUnsupportedCodec) || dec != nil {
			t.Errorf("%q: got %v, %v", codec, dec, err)
		}
	}
}

func TestOpusErrorNamesTheLibopusStatus(t *testing.T) {
	t.Parallel()
	err := error(&opusdec.OpusError{Code: -4})
	var oe *opusdec.OpusError
	if !errors.As(err, &oe) || oe.Code != -4 || err.Error() != "opusdec: libopus corrupted stream (-4)" {
		t.Fatalf("got %v", err)
	}
}

func BenchmarkDecodePCM8(b *testing.B) {
	frame := bytes.Repeat([]byte{0x12, 0x80, 0xff, 0x00}, 40) // 20 ms at 8 kHz
	dst := make([]byte, 0, 2*len(frame))
	b.SetBytes(int64(len(frame)))
	b.ReportAllocs()
	for b.Loop() {
		dst = opusdec.AppendPCM8(dst[:0], frame)
	}
	b.ReportMetric(float64(b.Elapsed().Nanoseconds())/float64(b.N), "ns/frame")
}
