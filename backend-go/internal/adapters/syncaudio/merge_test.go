package syncaudio

import (
	"bytes"
	"encoding/binary"
	"errors"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestOwnerBoundConcatenatedAudio(t *testing.T) {
	p := Player{Codec: crypt.New(strings.Repeat("x", 32))}
	chunk, err := p.Codec.SealAudioChunk("owner", []byte{1, 2})
	if err != nil {
		t.Fatal(err)
	}
	data := bytes.Repeat(chunk, 2)
	got, err := p.decode("owner", "part.batch.enc", data)
	if err != nil || !bytes.Equal(got, []byte{1, 2, 1, 2}) {
		t.Fatal(err, got)
	}
	for _, tc := range []struct {
		uid  string
		data []byte
	}{{"other", data}, {"owner", data[:len(data)-1]}, {"owner", append(data, 0)}} {
		if raw, e := p.decode(tc.uid, "part.batch.enc", tc.data); e == nil || raw != nil {
			t.Fatal("returned unauthenticated bytes")
		}
	}
}

func TestMergeSelector(t *testing.T) {
	var listing []chunk
	for _, name := range []string{"1.000.bin", "1.000.opus.enc", "1.000.enc", "2.000-3.000.batch.enc", "3.000.opus"} {
		p, ok := parseChunk("demo", "chunks/u/c/", &gcs.Object{Name: "chunks/u/c/" + name, Size: 32, Generation: 7})
		if !ok {
			t.Fatal(name)
		}
		listing = append(listing, p)
	}
	for _, key := range []string{"chunks/u/other/1.bin", "chunks/u/c/../1.bin", "chunks/u/c/1.0-2.0.bin", "chunks/u/c/NaN.bin"} {
		if _, ok := parseChunk("demo", "chunks/u/c/", &gcs.Object{Name: key, Size: 32, Generation: 7}); ok {
			t.Fatal(key)
		}
	}
	got, err := choose(listing, []any{int64(3), 1.0, 2.0})
	if err != nil || len(got) != 2 || got[0].priority != 2 || got[1].priority != 0 {
		t.Fatal(got, err)
	}
	for _, bad := range [][]any{nil, {math.NaN()}, {-1.0}, {1.0, 5.0}, {3.0}} {
		if _, err = choose(listing, bad); err == nil {
			t.Fatal("selected incomplete audio")
		}
	}
	if _, err = choose(nil, []any{1.0}); !errors.Is(err, errMissing) {
		t.Fatal(err)
	}
}

func TestSpanTrimGapAndBound(t *testing.T) {
	data := bytes.Repeat([]byte{1, 2}, 64)
	got, _, err := appendPCM(nil, data, 0.002, 0, true)
	if err != nil || !bytes.Equal(got, data[64:]) {
		t.Fatal(len(got), err)
	}
	got, _, err = appendPCM(nil, data, 0.002, 0, false)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatal("legacy overlap trimmed")
	}
	got, _, err = appendPCM(nil, data, 0, 0.002, true)
	if err != nil || !bytes.Equal(got, append(make([]byte, 64), data...)) {
		t.Fatal(len(got), err)
	}
	got, _, err = appendPCM(nil, data, 0, 0.001, true)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatal("sub-frame gap")
	}
	for _, start := range []float64{math.Inf(1), math.NaN(), 1e15} {
		if _, _, err = appendPCM(nil, data, 0, start, false); err == nil {
			t.Fatal("unbounded gap")
		}
	}
	audio := wav(data)
	if len(audio) != len(data)+44 || binary.LittleEndian.Uint32(audio[24:]) != 16000 || binary.LittleEndian.Uint32(audio[40:]) != 128 {
		t.Fatal("invalid wav")
	}
}

func TestStorageRejectsMismatchedRanges(t *testing.T) {
	for _, tc := range []struct {
		status       int
		extent, body string
	}{{200, "", "234"}, {206, "bytes 1-3/10", "234"}, {206, "bytes 2-4/10", "23"}, {412, "", ""}} {
		var reached atomic.Bool
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			reached.Store(true)
			if r.Header.Get("Range") != "bytes=2-4" || r.URL.Query().Get("ifGenerationMatch") != "7" {
				t.Error("lost range or generation")
			}
			w.Header().Set("Content-Range", tc.extent)
			w.WriteHeader(tc.status)
			if _, e := io.WriteString(w, tc.body); e != nil {
				t.Error(e)
			}
		}))
		t.Cleanup(server.Close)
		service, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
		if err != nil {
			t.Fatal(err)
		}
		p := Player{Objects: service.Objects, Cache: "demo"}
		play, err := p.media(t.Context(), &gcs.Object{Name: "example.mp3", Generation: 7, Size: 10}, "bytes=2-4")
		if !reached.Load() || !errors.Is(err, synchttp.ErrUnavailable) || play.Audio != nil {
			t.Fatal(tc, err)
		}
	}
}

func TestExpiredWAVIsNotSigned(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		if _, e := io.WriteString(w, `{"name":"merged/u/c/part.wav","size":"55","generation":"3","metadata":{"expires_at":"2026-12-01T00:00:00+00:00"}}`); e != nil {
			t.Error(e)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	p := Player{Objects: client.Objects, Clock: clock.Fixed{T: time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)}, Cache: "demo"}
	obj, generation, err := p.cached(t.Context(), "u/c/", "part", false)
	if err != nil || obj != nil || generation != 3 {
		t.Fatal("expired cache hit", generation, err)
	}
}

type packetDecoder struct{ closed bool }

func (d *packetDecoder) Decode(dst, packet []byte) ([]byte, error) {
	return append(dst, packet...), nil
}

func (d *packetDecoder) Close() error {
	d.closed = true
	return nil
}

func TestOpusContainer(t *testing.T) {
	var decoder packetDecoder
	p := Player{NewDecoder: func(sampleRate int) (Decoder, error) {
		if sampleRate != 16000 {
			t.Fatal(sampleRate)
		}
		return &decoder, nil
	}}
	// Two packets, six valid PCM bytes and two bytes of final-frame padding.
	raw := []byte{2, 0, 0, 0, 6, 0, 0, 0, 4, 0, 1, 2, 3, 4, 4, 0, 5, 6, 0, 0}
	got, err := p.decode("owner", "test.opus", raw)
	if err != nil || !decoder.closed || !bytes.Equal(got, []byte{1, 2, 3, 4, 5, 6}) {
		t.Fatal(got, err)
	}
	for _, invalid := range [][]byte{raw[:10], raw[:len(raw)-1], append(raw, 1)} {
		decoder.closed = false
		if _, err = p.decode("owner", "test.opus", invalid); !errors.Is(err, synchttp.ErrDecodeFailed) || !decoder.closed {
			t.Fatal(err)
		}
	}
}

func TestRejectUnknownSourceShapes(t *testing.T) {
	for _, metadata := range []map[string]string{{"framed_receipt": "id"}, {"v2_samples": "123"}, {"record_sample_rate": "48000"}} {
		part, ok := parseChunk("demo", "chunks/u/c/", &gcs.Object{Name: "chunks/u/c/1.000.bin", Size: 2, Generation: 1, Metadata: metadata})
		if !ok || supported(part) {
			t.Fatal(metadata)
		}
	}
}

func TestTrimInterruptedPCMSample(t *testing.T) {
	p := Player{Codec: crypt.New(strings.Repeat("x", 32))}
	raw := []byte{1, 2, 3}
	encrypted, err := p.Codec.SealAudioChunk("u", raw)
	if err != nil {
		t.Fatal(err)
	}
	for name, data := range map[string][]byte{"1.bin": raw, "1.batch.bin": raw, "1.enc": encrypted, "1.batch.enc": encrypted} {
		pcm, e := p.decode("u", name, data)
		if e != nil || !bytes.Equal(pcm, []byte{1, 2}) {
			t.Error(name, pcm, e)
		}
	}
}

func TestRollbackRefusesGenerationConflict(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("generation") != "8" || r.URL.Query().Get("ifGenerationMatch") != "8" {
			t.Error("unconditional rollback")
		}
		w.WriteHeader(http.StatusPreconditionFailed)
	}))
	t.Cleanup(server.Close)
	svc, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	run := playbackRun{Player: &Player{Objects: svc.Objects, Cache: "demo"}, created: []publication{{"merged/u/c/part.wav", 8}}}
	if !errors.Is(run.rollback(t.Context()), errRollback) {
		t.Fatal("lost cleanup failure")
	}
}
