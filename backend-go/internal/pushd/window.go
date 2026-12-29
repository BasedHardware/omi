package pushd

import (
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	custodyWindowSeconds = 60
	// The Python pusher limits buffered audio to 20 MiB and caps a window at
	// 4096 checkpoints when storage admission is enabled.
	maxCustodyPCMBytes = 20 << 20
	maxCustodyFrames   = 4096
)

// CustodyRun is the accepted PCM from one opcode 101, after timeline continuity
// has been applied. Discontinuity cuts before the run. GapBefore is the separate
// manifest flag and is preserved even if this is the first frame in a window.
type CustodyRun struct {
	ConversationID string
	Start          float64
	PCM            []byte
	GapBefore      bool
	Discontinuity  bool
}

// WindowBuffer holds one open custody window for a socket. Callers serialize
// access and own the closed windows handed back by Append and Cut.
type WindowBuffer struct {
	window       Window
	clock        clock.Clock
	opened       time.Time
	nextSequence int64
}

// NewWindowBuffer starts an empty socket buffer. root is the socket's custody
// source ID, which is reused for each window.
func NewWindowBuffer(sampleRate int, root string, timelineV2 bool) *WindowBuffer {
	return &WindowBuffer{window: Window{
		SampleRate: sampleRate,
		SourceRoot: root,
		TimelineV2: timelineV2,
	}}
}

// NewFramedWindowBuffer groups 16 kHz timeline audio by duration, including gaps.
func NewFramedWindowBuffer(root string, clk clock.Clock) *WindowBuffer {
	b := NewWindowBuffer(16000, root, true)
	b.window.Framed = true
	b.clock = clk
	return b
}

// Bytes reports the PCM bytes in the open window. The caller accounts for any
// closed windows it retains.
func (b *WindowBuffer) Bytes() int { return len(b.window.PCM) }

// Append copies one run and returns all windows closed by it, oldest first, each
// sealed. The 60-second threshold is checked after appending the entire run so its
// checkpoint stays intact. An invalid run leaves the open window untouched. A window
// that fails its seal is an error, after which the buffer must not be used.
func (b *WindowBuffer) Append(run CustodyRun) ([]SealedWindow, error) {
	if run.PCM == nil {
		return nil, nil
	}
	w := &b.window
	// Bound the open PCM together with any windows this call hands back.
	if len(run.PCM) > maxCustodyPCMBytes-len(w.PCM) || math.IsNaN(run.Start) || math.IsInf(run.Start, 0) {
		return nil, ErrCustodyWindow
	}
	flushBytes := w.SampleRate * 2 * custodyWindowSeconds
	boundary := run.Discontinuity
	var now time.Time
	if w.Framed {
		now = b.clock.Now()
		boundary = len(w.PCM)+len(run.PCM) > flushBytes || now.Sub(b.opened) >= custodyWindowSeconds*time.Second
	}
	cutBefore := len(w.Frames) > 0 && (boundary || run.ConversationID != w.ConversationID || len(w.Frames) == maxCustodyFrames)
	offset := len(w.PCM)
	if cutBefore {
		offset = 0
	} else if len(w.Frames) > 0 {
		previous := w.Frames[len(w.Frames)-1]
		end := previous.Start + float64(previous.Samples)/float64(w.SampleRate)
		if run.Start-end < -AudioTimelineTolerance {
			run.Start = end
		}
		run.GapBefore = math.Abs(run.Start-end) > discontinuityGap
	}
	frame, err := NewCustodyFrame(b.nextSequence, offset, run.PCM, run.Start, run.GapBefore)
	if err != nil {
		return nil, err
	}

	var closed []SealedWindow
	if cutBefore {
		previous, ok, sealErr := b.Cut()
		if sealErr != nil {
			return nil, sealErr
		}
		if ok {
			closed = append(closed, previous)
		}
	}
	b.appendFrame(frame, run, flushBytes, now)
	b.nextSequence++
	if len(w.PCM) >= flushBytes {
		window, _, sealErr := b.Cut()
		if sealErr != nil {
			return nil, sealErr
		}
		closed = append(closed, window)
	}
	return closed, nil
}

// Cut seals and hands off the open window at a control or tail boundary. The buffer
// no longer retains the payload or checkpoints, and the next sequence is preserved.
// A window that fails its seal stays in the buffer and is returned as an error.
func (b *WindowBuffer) Cut() (SealedWindow, bool, error) {
	w := b.window
	if len(w.PCM) == 0 {
		b.window.Frames = nil
		return SealedWindow{}, false, nil
	}
	sealed, err := Seal(w)
	if err != nil {
		return SealedWindow{}, false, err
	}
	b.window = Window{SampleRate: w.SampleRate, SourceRoot: w.SourceRoot, TimelineV2: w.TimelineV2, Framed: w.Framed}
	return sealed, true, nil
}

func (b *WindowBuffer) appendFrame(frame CustodyFrame, run CustodyRun, flushBytes int, now time.Time) {
	w := &b.window
	if len(w.Frames) == 0 {
		b.opened = now
		w.ConversationID = run.ConversationID
		w.Start = run.Start
		w.FirstSequence = frame.Sequence
	}

	needed := len(w.PCM) + len(run.PCM)
	if needed > cap(w.PCM) {
		// Grow lazily, and reserve only what is needed for a closing run.
		capacity := max(needed, min(cap(w.PCM)*2, flushBytes))
		pcm := make([]byte, len(w.PCM), capacity)
		copy(pcm, w.PCM)
		w.PCM = pcm
	}
	w.PCM = append(w.PCM, run.PCM...)
	w.Frames = append(w.Frames, frame)
}
