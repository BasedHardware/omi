package rules

import (
	"math"
	"time"
)

// Flush policy and the LEP1 limits it guards. lep's tests check the limits equal its fields.
const (
	// DefaultCoalesce is the duration trigger until Python's first edge_control.
	DefaultCoalesce = 40 * time.Millisecond
	// GapLimit: a batch is flushed when its stream pauses for longer than this.
	GapLimit = 100 * time.Millisecond
	// AgeLimit: a batch is flushed when its oldest frame is this old.
	AgeLimit = 250 * time.Millisecond
	// SizeLimit: a batch is flushed when its encoded size, without VAD, exceeds this.
	SizeLimit = 64 << 10
	// MaxFrames is the most frames one batch can count.
	MaxFrames = math.MaxUint16
	// MaxFrameBytes is the longest raw frame or claim LEP1 can carry.
	MaxFrameBytes = math.MaxUint16
	// MaxTinyBytes is the longest binary message that travels alone as a tiny batch.
	MaxTinyBytes = 2
	// BatchHeaderSize and FrameEntrySize are LEP1's fixed parts.
	BatchHeaderSize = 16
	FrameEntrySize  = 16
)

// FrameKind is what the session made of one client binary message.
type FrameKind uint8

const (
	// FrameAudio decoded, possibly to nothing.
	FrameAudio FrameKind = iota
	// FrameTiny is MaxTinyBytes or shorter and is not decoded.
	FrameTiny
	// FrameDecodeFailed is a frame the decoder refused.
	FrameDecodeFailed
)

// FrameKinds lists every FrameKind.
func FrameKinds() []FrameKind { return []FrameKind{FrameAudio, FrameTiny, FrameDecodeFailed} }

// KindOf classifies a binary message by its length and the decoder's verdict.
func KindOf(rawLen int, decodeFailed bool) FrameKind {
	switch {
	case rawLen <= MaxTinyBytes:
		return FrameTiny
	case decodeFailed:
		return FrameDecodeFailed
	default:
		return FrameAudio
	}
}

// Flush is why a batch is sent now, or FlushNone.
type Flush uint8

const (
	// FlushNone means nothing to send.
	FlushNone Flush = iota
	// FlushDuration means the decoded audio reached the coalesce duration.
	FlushDuration
	// FlushGap means the stream paused for more than GapLimit. The batch carries flush_reason_gap.
	FlushGap
	// FlushAge means the oldest frame is AgeLimit old.
	FlushAge
	// FlushSize means over SizeLimit, or MaxFrames frames.
	FlushSize
	// FlushBarrier means client text follows and must not overtake the audio before it.
	FlushBarrier
	// FlushTiny means a tiny frame, which goes alone.
	FlushTiny
	// FlushDecodeFailed means a frame the decoder refused, which goes alone.
	FlushDecodeFailed
	// FlushClose means the client closed or the edge is draining.
	FlushClose
)

// Flushes lists every Flush.
func Flushes() []Flush {
	return []Flush{
		FlushNone, FlushDuration, FlushGap, FlushAge, FlushSize, FlushBarrier, FlushTiny, FlushDecodeFailed, FlushClose,
	}
}

// Frame is what the flush policy needs to know of one binary message.
type Frame struct {
	// At is when the edge received it. Pass a time with a monotonic reading.
	At                       time.Time
	RawLen, ClaimLen, PCMLen int
}

// Step is the session's work for one frame. If Before is not FlushNone, send the pending
// batch first. Then add the frame. If After is not FlushNone, send the pending batch, which
// now ends with the frame. A tiny or failed frame always leaves with After, alone.
type Step struct {
	Before, After Flush
}

// Coalescer is the flush policy for one session's pending batch, as a state machine over
// explicit times. It holds lengths and times only; the session holds the bytes.
type Coalescer struct {
	rate     int64
	coalesce time.Duration
	frames   int
	size     int
	samples  int64
	first    time.Time
	last     time.Time
}

// NewCoalescer starts a policy for PCM at rate samples per second, with DefaultCoalesce.
func NewCoalescer(rate int) Coalescer {
	return Coalescer{rate: int64(rate), coalesce: DefaultCoalesce, size: BatchHeaderSize}
}

// Pending is the number of frames waiting to be sent.
func (c *Coalescer) Pending() int { return c.frames }

// SetCoalesce applies an edge_control's duration and says whether the pending batch already
// meets it.
func (c *Coalescer) SetCoalesce(d time.Duration) Flush {
	c.coalesce = d
	if c.frames > 0 && c.full() {
		return c.reset(FlushDuration)
	}
	return FlushNone
}

// Add decides what one frame means for the pending batch.
func (c *Coalescer) Add(kind FrameKind, f Frame) Step {
	var step Step
	switch kind {
	case FrameTiny, FrameDecodeFailed:
		reason := FlushTiny
		if kind == FrameDecodeFailed {
			reason = FlushDecodeFailed
		}
		step.Before = c.due(f.At)
		if step.Before == FlushNone {
			step.Before = c.flushIfPending(reason)
		}
		c.add(f)
		step.After = c.reset(reason)
		return step
	case FrameAudio:
	}
	step.Before = c.due(f.At)
	c.add(f)
	switch {
	case c.full():
		step.After = c.reset(FlushDuration)
	case c.size > SizeLimit || c.frames >= MaxFrames:
		step.After = c.reset(FlushSize)
	}
	return step
}

// Barrier is called at now, before client text is forwarded.
func (c *Coalescer) Barrier(now time.Time) Flush { return c.end(now, FlushBarrier) }

// Close is called at now, when the client closes or the edge drains.
func (c *Coalescer) Close(now time.Time) Flush { return c.end(now, FlushClose) }

// end flushes whatever is pending, as a gap or age flush if one was already due.
func (c *Coalescer) end(now time.Time, reason Flush) Flush {
	if due := c.due(now); due != FlushNone {
		return due
	}
	return c.flushIfPending(reason)
}

// Tick is called at Deadline, or any time: it flushes a batch whose stream paused or whose
// oldest frame is too old.
func (c *Coalescer) Tick(now time.Time) Flush { return c.due(now) }

// Deadline is when Tick will next flush if no frame arrives, and false if nothing is pending.
func (c *Coalescer) Deadline() (time.Time, bool) {
	if c.frames == 0 {
		return time.Time{}, false
	}
	gap, age := c.last.Add(GapLimit+time.Nanosecond), c.first.Add(AgeLimit)
	if gap.Before(age) {
		return gap, true
	}
	return age, true
}

// due flushes the pending batch if, at now, its stream has paused or its oldest frame is old.
func (c *Coalescer) due(now time.Time) Flush {
	switch {
	case c.frames == 0:
		return FlushNone
	case now.Sub(c.last) > GapLimit:
		return c.reset(FlushGap)
	case now.Sub(c.first) >= AgeLimit:
		return c.reset(FlushAge)
	default:
		return FlushNone
	}
}

func (c *Coalescer) add(f Frame) {
	if c.frames == 0 {
		c.first = f.At
	}
	c.last = f.At
	c.frames++
	c.size += FrameEntrySize + f.RawLen + f.ClaimLen + f.PCMLen
	c.samples += int64(f.PCMLen / 2)
}

// full: the decoded audio, samples/rate seconds, has reached the coalesce duration.
func (c *Coalescer) full() bool {
	return c.samples*int64(time.Second) >= c.coalesce.Nanoseconds()*c.rate
}

func (c *Coalescer) flushIfPending(reason Flush) Flush {
	if c.frames == 0 {
		return FlushNone
	}
	return c.reset(reason)
}

func (c *Coalescer) reset(reason Flush) Flush {
	c.frames, c.size, c.samples = 0, BatchHeaderSize, 0
	c.first, c.last = time.Time{}, time.Time{}
	return reason
}
