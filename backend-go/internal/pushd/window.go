package pushd

import "math"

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

// Bytes reports the PCM bytes in the open window. The caller accounts for any
// closed windows it retains.
func (b *WindowBuffer) Bytes() int { return len(b.window.PCM) }

// Append copies one run and returns all windows closed by it, oldest first, each
// sealed. The 60-second threshold is checked after appending the entire run so its
// checkpoint stays intact. An invalid run leaves the open window untouched. A window
// that fails its seal is an error, after which the buffer must not be used.
func (b *WindowBuffer) Append(run CustodyRun) ([]SealedWindow, error) {
	if len(run.PCM) == 0 {
		return nil, nil
	}
	w := &b.window
	// Bound the open PCM together with any windows this call hands back.
	if len(run.PCM) > maxCustodyPCMBytes-len(w.PCM) || math.IsNaN(run.Start) || math.IsInf(run.Start, 0) {
		return nil, ErrCustodyWindow
	}
	cutBefore := len(w.PCM) > 0 && (run.Discontinuity ||
		run.ConversationID != w.ConversationID || len(w.Frames) == maxCustodyFrames)
	offset := len(w.PCM)
	if cutBefore {
		offset = 0
	}
	frame, err := NewCustodyFrame(b.nextSequence, offset, run.PCM, run.Start, run.GapBefore)
	if err != nil {
		return nil, err
	}

	var closed []SealedWindow
	if cutBefore {
		previous, _, sealErr := b.Cut()
		if sealErr != nil {
			return nil, sealErr
		}
		closed = append(closed, previous)
	}
	if len(w.PCM) == 0 {
		w.ConversationID = run.ConversationID
		w.Start = run.Start
		w.FirstSequence = frame.Sequence
	}
	flushBytes := w.SampleRate * 2 * custodyWindowSeconds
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
		return SealedWindow{}, false, nil
	}
	sealed, err := Seal(w)
	if err != nil {
		return SealedWindow{}, false, err
	}
	b.window = Window{SampleRate: w.SampleRate, SourceRoot: w.SourceRoot, TimelineV2: w.TimelineV2}
	return sealed, true, nil
}
