package pushd

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestWindowBufferPythonBoundaries(t *testing.T) {
	t.Parallel()
	type event struct {
		Kind          string  `json:"kind"`
		CID           string  `json:"cid"`
		Start         float64 `json:"start"`
		Samples       int     `json:"samples"`
		Value         byte    `json:"value"`
		Discontinuity bool    `json:"discontinuity"`
		GapBefore     bool    `json:"gap_before"`
	}
	type checkpoint struct {
		Sequence   int64   `json:"sequence"`
		ByteOffset int     `json:"byte_offset"`
		Bytes      int     `json:"bytes"`
		Start      float64 `json:"start"`
		Samples    int     `json:"samples"`
		GapBefore  bool    `json:"gap_before"`
		SHA256     string  `json:"sha256"`
	}
	type expected struct {
		After         int          `json:"after"`
		CID           string       `json:"cid"`
		Start         float64      `json:"start"`
		FirstSequence int64        `json:"first_sequence"`
		PCMSHA256     string       `json:"pcm_sha256"`
		Frames        []checkpoint `json:"frames"`
	}
	var golden struct {
		Buffer map[string]struct {
			SampleRate int        `json:"sample_rate"`
			TimelineV2 bool       `json:"timeline_v2"`
			Events     []event    `json:"events"`
			Windows    []expected `json:"windows"`
		} `json:"buffer"`
	}
	data, err := os.ReadFile("testdata/window/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &golden); err != nil {
		t.Fatal(err)
	}
	fixtures := golden.Buffer
	if len(fixtures) == 0 {
		t.Fatal("no buffer fixtures")
	}

	for name, fixture := range fixtures {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			const root = "0123456789abcdef0123456789abcdef"
			buffer := NewWindowBuffer(fixture.SampleRate, root, fixture.TimelineV2)
			windowIndex := 0
			for i, event := range fixture.Events {
				var closed []SealedWindow
				if event.Kind == "101" {
					run := CustodyRun{
						ConversationID: event.CID, Start: event.Start,
						PCM:       bytes.Repeat([]byte{event.Value, 0}, event.Samples),
						GapBefore: event.GapBefore, Discontinuity: event.Discontinuity,
					}
					windows, appendErr := buffer.Append(run)
					if appendErr != nil {
						t.Fatal(appendErr)
					}
					closed = windows
				} else if window, ok, cutErr := buffer.Cut(); cutErr != nil {
					t.Fatal(cutErr)
				} else if ok {
					closed = []SealedWindow{window}
				}
				for _, sealed := range closed {
					if err := sealed.Verify(); err != nil {
						t.Fatal(err)
					}
					window := sealed.Window()
					if windowIndex >= len(fixture.Windows) {
						t.Fatalf("extra window at event %d", i)
					}
					want := fixture.Windows[windowIndex]
					windowIndex++
					if err := window.Validate(); err != nil {
						t.Fatal(err)
					}
					if i != want.After || window.ConversationID != want.CID || window.Start != want.Start ||
						window.FirstSequence != want.FirstSequence || window.PCMSHA256() != want.PCMSHA256 ||
						window.SourceRoot != root || window.SampleRate != fixture.SampleRate || window.TimelineV2 != fixture.TimelineV2 ||
						len(window.Frames) != len(want.Frames) {
						t.Fatalf("window %d at event %d: got owner=%q start=%g sequence=%d hash=%s (%d frames), want %+v",
							windowIndex, i, window.ConversationID, window.Start, window.FirstSequence, window.PCMSHA256(), len(window.Frames), want)
					}
					for j, frame := range want.Frames {
						if checkpoint(window.Frames[j]) != frame {
							t.Fatalf("window %d frame %d: got %+v, want %+v", windowIndex, j, window.Frames[j], frame)
						}
					}
				}
			}
			if windowIndex != len(fixture.Windows) || buffer.Bytes() != 0 {
				t.Fatalf("closed %d windows with %d bytes still held", windowIndex, buffer.Bytes())
			}
		})
	}
}

func TestWindowBufferTransferAndValidation(t *testing.T) {
	t.Parallel()
	buffer := NewWindowBuffer(16000, "root", true)
	input := []byte{1, 2}
	if windows, err := buffer.Append(CustodyRun{Start: 1, PCM: input}); err != nil || len(windows) != 0 {
		t.Fatalf("append closed %d windows, err=%v", len(windows), err)
	}
	input[0] = 99
	for _, run := range []CustodyRun{
		{ConversationID: "linked", Start: 2, PCM: []byte{7}, Discontinuity: true},
		{Start: math.NaN(), PCM: input},
		{Start: 2, PCM: make([]byte, maxCustodyPCMBytes)},
	} {
		windows, err := buffer.Append(run)
		if !errors.Is(err, ErrCustodyWindow) || len(windows) != 0 || buffer.Bytes() != 2 {
			t.Fatalf("invalid append closed %d windows, held %d bytes, err=%v", len(windows), buffer.Bytes(), err)
		}
	}
	if windows, err := buffer.Append(CustodyRun{Discontinuity: true}); err != nil || len(windows) != 0 {
		t.Fatalf("empty append closed %d windows, err=%v", len(windows), err)
	}
	windows, err := buffer.Append(CustodyRun{ConversationID: "linked", Start: 2, PCM: input})
	if err != nil || len(windows) != 1 {
		t.Fatalf("conversation change closed %d windows, err=%v", len(windows), err)
	}
	sealed, ok, err := buffer.Cut()
	last := sealed.Window()
	if err != nil || !ok || last.ConversationID != "linked" || last.FirstSequence != 1 || buffer.Bytes() != 0 {
		t.Fatalf("tail = %+v, present=%t, %d bytes held", last, ok, buffer.Bytes())
	}
	if first := windows[0].Window(); first.ObjectName() != "unlinked/0/0/root/0" || !bytes.Equal(first.PCM, []byte{1, 2}) {
		t.Fatalf("unlinked window changed after subsequent appends: %+v", first)
	}
	if _, ok, err := buffer.Cut(); ok || err != nil {
		t.Fatalf("empty cut returned a window: %v", err)
	}
}

func TestWindowBufferBoundsTinyRuns(t *testing.T) {
	t.Parallel()
	buffer := NewWindowBuffer(48000, "root", false)
	for i := range maxCustodyFrames {
		windows, err := buffer.Append(CustodyRun{Start: float64(i) / 48000, PCM: []byte{0, 1}})
		if err != nil || len(windows) != 0 {
			t.Fatalf("append %d closed %d windows, err=%v", i, len(windows), err)
		}
	}
	windows, err := buffer.Append(CustodyRun{Start: float64(maxCustodyFrames) / 48000, PCM: []byte{0, 1}})
	if err != nil || len(windows) != 1 || len(windows[0].Window().Frames) != maxCustodyFrames || buffer.Bytes() != 2 {
		t.Fatalf("checkpoint cap closed %d windows, held %d bytes, err=%v", len(windows), buffer.Bytes(), err)
	}
	sealed, ok, err := buffer.Cut()
	tail := sealed.Window()
	if err != nil || !ok || tail.FirstSequence != maxCustodyFrames || tail.Frames[0].ByteOffset != 0 {
		t.Fatalf("tail after checkpoint cap = %+v, present=%t", tail, ok)
	}
}

func TestFramedWindowAgeLimit(t *testing.T) {
	t.Parallel()
	clk := &clock.Fixed{T: time.Unix(1, 0)}
	buffer := NewFramedWindowBuffer("root", clk)
	start := clk.Now()
	for i, age := range []time.Duration{0, 60*time.Second - time.Nanosecond, 60 * time.Second} {
		clk.T = start.Add(age)
		closed, err := buffer.Append(CustodyRun{Start: float64(i), PCM: []byte{1, 2}, Discontinuity: i > 0, GapBefore: i > 0})
		if err != nil {
			t.Fatal(err)
		}
		if i < 2 && len(closed) != 0 {
			t.Fatal("early cut")
		}
		if i == 2 && (len(closed) != 1 || !closed[0].Window().Framed || len(closed[0].Window().Frames) != 2) {
			t.Fatal("missed 60 second boundary")
		}
	}
	next, ok, err := buffer.Cut()
	if err != nil || !ok || !next.Window().Framed || !next.Window().Frames[0].GapBefore {
		t.Fatal("lost first gap of next framed window")
	}
}
