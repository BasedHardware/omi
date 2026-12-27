//go:build cgo && libopus

package opusdec_test

import (
	"bytes"
	"errors"
	"runtime"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
)

// requireFixtureLibopus fails when the linked libopus is not the one the fixtures were
// generated with: decoder output is only promised identical for the same library build.
func requireFixtureLibopus(tb testing.TB, m fixtureManifest) {
	tb.Helper()
	if got := opusdec.Version(); got != m.Libopus ||
		(runtime.GOARCH != goarch(m.Machine) && !linuxAMD64Fixtures()) {
		tb.Fatalf("fixtures are from %s on %s; this test links %s on %s. Regenerate them with "+
			"testdata/generate.py against the libopus this binary ships with", m.Libopus, m.Machine, got, runtime.GOARCH)
	}
}

func linuxAMD64Fixtures() bool { return runtime.GOOS == "linux" && runtime.GOARCH == "amd64" }

func goarch(machine string) string {
	switch machine {
	case "x86_64":
		return "amd64"
	case "aarch64":
		return "arm64"
	default:
		return machine
	}
}

func TestOpusMatchesPythonOpuslibByteForByte(t *testing.T) {
	t.Parallel()
	m, cases := opusCases(t)
	requireFixtureLibopus(t, m)
	if linuxAMD64Fixtures() {
		var overrides map[string]map[int][]byte
		readJSON(t, "linux_amd64.json", &overrides)
		for _, c := range cases {
			for i, out := range overrides[c.Name] {
				c.Frames[i].Out = out
			}
		}
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			dec, err := opusdec.New(c.Codec, c.SampleRate)
			if err != nil {
				t.Fatal(err)
			}
			defer closeDecoder(t, dec)
			// One decoder for the whole case: state carries from frame to frame, as in a session.
			var stream, want []byte
			for i, f := range c.Frames {
				before := len(stream)
				stream, err = dec.Decode(stream, f.In)
				checkFrame(t, i, f, stream[before:], err)
				want = append(want, f.Out...)
			}
			if !bytes.Equal(stream, want) {
				t.Fatalf("concatenated PCM differs: %d bytes, want %d", len(stream), len(want))
			}
		})
	}
}

func checkFrame(t *testing.T, i int, f fixtureFrame, got []byte, err error) {
	t.Helper()
	if f.Error != 0 {
		var oe *opusdec.OpusError
		if !errors.As(err, &oe) || oe.Code != f.Error || len(got) != 0 {
			t.Fatalf("frame %d: got %d bytes, %v; Python raised OpusError(%d)", i, len(got), err, f.Error)
		}
		return
	}
	if err != nil {
		t.Fatalf("frame %d: %v", i, err)
	}
	if !bytes.Equal(got, f.Out) {
		t.Fatalf("frame %d: %d bytes differ from Python's %d (first diff at %d)", i, len(got), len(f.Out), firstDiff(got, f.Out))
	}
}

func firstDiff(a, b []byte) int {
	for i := range min(len(a), len(b)) {
		if a[i] != b[i] {
			return i
		}
	}
	return min(len(a), len(b))
}

func closeDecoder(tb testing.TB, dec opusdec.Decoder) {
	tb.Helper()
	if err := dec.Close(); err != nil {
		tb.Fatal(err)
	}
}

func TestOpusRejectedFrameKeepsDstAndDecoderState(t *testing.T) {
	t.Parallel()
	_, cases := opusCases(t)
	c := cases[0]
	// Two decoders over the same valid frames; one also sees a rejected packet first.
	clean, err := opusdec.NewOpus(c.SampleRate)
	if err != nil {
		t.Fatal(err)
	}
	defer closeDecoder(t, clean)
	hit, err := opusdec.NewOpus(c.SampleRate)
	if err != nil {
		t.Fatal(err)
	}
	defer closeDecoder(t, hit)
	prefix := []byte("kept")
	got, err := hit.Decode(prefix, []byte{0xff, 0xff, 0xff})
	var oe *opusdec.OpusError
	if !errors.As(err, &oe) || oe.Code != -4 || !bytes.Equal(got, prefix) {
		t.Fatalf("got %q, %v", got, err)
	}
	for i, f := range c.Frames {
		a, errA := clean.Decode(nil, f.In)
		b, errB := hit.Decode(nil, f.In)
		if errA != nil || errB != nil || !bytes.Equal(a, b) {
			t.Fatalf("frame %d: state moved after a rejected packet (%v, %v)", i, errA, errB)
		}
	}
}

func TestOpusOutputIsBoundedByDecodeCapacity(t *testing.T) {
	t.Parallel()
	_, cases := opusCases(t)
	for _, c := range cases {
		for i, f := range c.Frames {
			if len(f.Out) > 2*opusdec.DecodeCapacity(c.SampleRate) {
				t.Fatalf("%s frame %d: %d bytes over capacity", c.Name, i, len(f.Out))
			}
		}
	}
	dec, err := opusdec.NewOpus(16000)
	if err != nil {
		t.Fatal(err)
	}
	defer closeDecoder(t, dec)
	// A 120 ms packet fills the buffer exactly; libopus never writes past it.
	music := findCase(t, cases, "music_16k_mixed_durations")
	longest := 0
	for _, f := range music.Frames {
		out, err := dec.Decode(nil, f.In)
		if err != nil {
			t.Fatal(err)
		}
		longest = max(longest, len(out))
	}
	if longest != 2*opusdec.DecodeCapacity(16000) {
		t.Fatalf("longest frame %d bytes, want the full capacity %d", longest, 2*opusdec.DecodeCapacity(16000))
	}
}

func findCase(t *testing.T, cases []fixtureCase, name string) fixtureCase {
	t.Helper()
	for _, c := range cases {
		if c.Name == name {
			return c
		}
	}
	t.Fatalf("no fixture %s", name)
	return fixtureCase{}
}

func TestOpusCloseIsIdempotentAndRefusesLaterFrames(t *testing.T) {
	t.Parallel()
	dec, err := opusdec.NewOpus(16000)
	if err != nil {
		t.Fatal(err)
	}
	closeDecoder(t, dec)
	closeDecoder(t, dec)
	if got, err := dec.Decode([]byte{1}, []byte{0xf8, 0xff, 0xfe}); !errors.Is(err, opusdec.ErrClosed) || !bytes.Equal(got, []byte{1}) {
		t.Fatalf("decode after close: %v, %v", got, err)
	}
}

func TestNewOpusRefusesARateLibopusDoesNotSupport(t *testing.T) {
	t.Parallel()
	dec, err := opusdec.NewOpus(44100)
	var oe *opusdec.OpusError
	if !errors.As(err, &oe) || oe.Code != -1 || dec != nil {
		t.Fatalf("got %v, %v", dec, err)
	}
	if d, err := opusdec.New("opus", 44100); err == nil || d != nil {
		t.Fatalf("New: got %v, %v", d, err)
	}
}

func TestCollectorFreesOnlyDecodersNobodyClosed(t *testing.T) {
	// Not parallel: it forces collections. A closed decoder that the collector freed again
	// would be a double free and abort the process; an unclosed one is freed by its cleanup.
	for i := range 2000 {
		dec, err := opusdec.NewOpus(48000)
		if err != nil {
			t.Fatal(err)
		}
		if i%2 == 0 {
			closeDecoder(t, dec)
		}
	}
	for range 3 {
		runtime.GC()
		time.Sleep(10 * time.Millisecond)
	}
	dec, err := opusdec.NewOpus(48000)
	if err != nil {
		t.Fatal(err)
	}
	closeDecoder(t, dec)
}

func BenchmarkDecodeOpus(b *testing.B) {
	m := loadManifest(b)
	requireFixtureLibopus(b, m)
	for _, name := range []string{"speech_16k_10ms", "speech_16k_fs320", "speech_48k_20ms", "music_16k_mixed_durations"} {
		c := loadCase(b, name)
		b.Run(name, func(b *testing.B) {
			dec, err := opusdec.New(c.Codec, c.SampleRate)
			if err != nil {
				b.Fatal(err)
			}
			defer closeDecoder(b, dec)
			dst := make([]byte, 0, 2*opusdec.DecodeCapacity(c.SampleRate))
			var pcm int64
			i := 0
			b.ReportAllocs()
			for b.Loop() {
				f := c.Frames[i%len(c.Frames)]
				i++
				dst, err = dec.Decode(dst[:0], f.In)
				if err != nil {
					b.Fatal(err)
				}
				pcm += int64(len(dst))
			}
			b.ReportMetric(float64(b.Elapsed().Nanoseconds())/float64(b.N), "ns/frame")
			b.ReportMetric(float64(pcm)/float64(b.N)/2, "samples/frame")
		})
	}
}
