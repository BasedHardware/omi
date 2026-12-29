package synchttp

import (
	"errors"
	"io"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type audioStreamProbe struct {
	left   int64
	sent   int64
	closed bool
}

func (p *audioStreamProbe) Read(b []byte) (int, error) {
	if p.left == 0 {
		return 0, io.EOF
	}
	n := min(int64(len(b)), p.left)
	p.left -= n
	clear(b[:n])
	return int(n), nil
}
func (p *audioStreamProbe) Close() error                { p.closed = true; return nil }
func (p *audioStreamProbe) Write(b []byte) (int, error) { p.sent += int64(len(b)); return len(b), nil }
func (p *audioStreamProbe) Flush() error                { return nil }

func TestRenditionStream(t *testing.T) {
	const large = 34 << 20
	for _, tc := range []struct {
		name, spec         string
		actual, size, sent int64
		status             int
		fail               bool
	}{
		{"full", "", large, large, large, 200, false},
		{"suffix", "bytes=-5", large, large, 5, 206, false},
		{"prefix", "bytes=0-9", large, large, 10, 206, false},
		{"invalid", "bytes=2-1", large, large, 0, 416, false},
		{"short", "", 2, 5, 2, 200, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			stream := &audioStreamProbe{left: tc.actual}
			out := streamRendition(PlaybackRequest{Range: tc.spec, Conversation: "c", FileID: "a"}, stream, tc.size, false)
			if out.Status != tc.status || out.Raw != nil {
				t.Fatalf("response status %d, buffered %d", out.Status, len(out.Raw))
			}
			if out.StreamWithCall != nil {
				err := out.StreamWithCall(t.Context(), apitest.CallForTest(t, "u"), stream)
				if (err != nil) != tc.fail || tc.fail && !errors.Is(err, io.EOF) {
					t.Fatal(err)
				}
			}
			if !stream.closed || stream.sent != tc.sent {
				t.Fatalf("closed=%t sent=%d", stream.closed, stream.sent)
			}
		})
	}
}
