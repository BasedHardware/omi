package rules_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

var t0 = time.Unix(1765324800, 0)

// opus20 is a 20 ms Opus frame at 16 kHz received at ms milliseconds.
func opus20(ms int) rules.Frame {
	return rules.Frame{At: t0.Add(time.Duration(ms) * time.Millisecond), RawLen: 80, PCMLen: 640}
}

func at(ms int) time.Time { return t0.Add(time.Duration(ms) * time.Millisecond) }

func TestTheDurationTriggerIs40msUntilEdgeControlSetsIt(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	if s := c.Add(rules.FrameAudio, opus20(0)); s != (rules.Step{}) {
		t.Fatalf("20 ms flushed: %+v", s)
	}
	if s := c.Add(rules.FrameAudio, opus20(20)); s.After != rules.FlushDuration || s.Before != rules.FlushNone {
		t.Fatalf("40 ms did not flush: %+v", s)
	}
	if c.SetCoalesce(200*time.Millisecond) != rules.FlushNone {
		t.Fatal("an empty batch was flushed")
	}
	for ms := 40; ms < 220; ms += 20 {
		if s := c.Add(rules.FrameAudio, opus20(ms)); s != (rules.Step{}) {
			t.Fatalf("frame at %d ms flushed a 200 ms batch early: %+v", ms, s)
		}
	}
	if s := c.Add(rules.FrameAudio, opus20(220)); s.After != rules.FlushDuration {
		t.Fatalf("200 ms of audio did not flush: %+v", s)
	}
}

func TestLoweringTheDurationFlushesABatchThatAlreadyMeetsIt(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	c.SetCoalesce(200 * time.Millisecond)
	c.Add(rules.FrameAudio, opus20(0))
	c.Add(rules.FrameAudio, opus20(20))
	if got := c.SetCoalesce(40 * time.Millisecond); got != rules.FlushDuration || c.Pending() != 0 {
		t.Fatalf("SetCoalesce = %v with %d pending, want a duration flush", got, c.Pending())
	}
}

func TestEightKilohertzAudioIsTimedAtItsOwnRate(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(8000)
	// 320 samples at 8 kHz is 40 ms.
	if s := c.Add(rules.FrameAudio, rules.Frame{At: t0, RawLen: 320, PCMLen: 640}); s.After != rules.FlushDuration {
		t.Fatalf("40 ms at 8 kHz did not flush: %+v", s)
	}
}

func TestAReceiptGapOver100msFlushesThePendingBatchAsAGap(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	c.Add(rules.FrameAudio, opus20(0))
	if s := c.Add(rules.FrameAudio, rules.Frame{At: at(0).Add(rules.GapLimit), RawLen: 3}); s.Before != rules.FlushNone {
		t.Fatalf("a gap of exactly 100 ms flushed: %+v", s)
	}
	s := c.Add(rules.FrameAudio, rules.Frame{At: at(100).Add(rules.GapLimit + time.Nanosecond), RawLen: 3})
	if s.Before != rules.FlushGap || c.Pending() != 1 {
		t.Fatalf("a gap over 100 ms: %+v with %d pending, want a gap flush before the new frame", s, c.Pending())
	}
	if got := c.Tick(at(201)); got != rules.FlushNone {
		t.Fatalf("Tick flushed early: %v", got)
	}
	if got := c.Tick(at(301)); got != rules.FlushGap || c.Pending() != 0 {
		t.Fatalf("Tick after a 100 ms pause = %v, want a gap flush", got)
	}
}

func TestTheOldestFrameIsSentWithin250ms(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	c.SetCoalesce(500 * time.Millisecond)
	// A frame every 90 ms with almost no audio: no gap and no duration trigger.
	for ms := 0; ms < 250; ms += 90 {
		if s := c.Add(rules.FrameAudio, rules.Frame{At: at(ms), RawLen: 3, PCMLen: 2}); s != (rules.Step{}) {
			t.Fatalf("frame at %d ms flushed: %+v", ms, s)
		}
	}
	if got := c.Tick(at(249)); got != rules.FlushNone {
		t.Fatalf("Tick at 249 ms = %v", got)
	}
	if got := c.Tick(at(250)); got != rules.FlushAge {
		t.Fatalf("Tick at 250 ms = %v, want an age flush", got)
	}
	c.Add(rules.FrameAudio, rules.Frame{At: at(300), RawLen: 3})
	c.Add(rules.FrameAudio, rules.Frame{At: at(390), RawLen: 3})
	c.Add(rules.FrameAudio, rules.Frame{At: at(480), RawLen: 3})
	if s := c.Add(rules.FrameAudio, rules.Frame{At: at(550), RawLen: 3}); s.Before != rules.FlushAge {
		t.Fatalf("a frame arriving after a missed tick: %+v, want an age flush first", s)
	}
}

func TestDeadlineIsTheEarlierOfTheGapAndTheAge(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	if _, ok := c.Deadline(); ok {
		t.Fatal("an empty batch has a deadline")
	}
	c.SetCoalesce(500 * time.Millisecond)
	c.Add(rules.FrameAudio, rules.Frame{At: at(0), RawLen: 3})
	if d, _ := c.Deadline(); !d.Equal(at(100).Add(time.Nanosecond)) {
		t.Fatalf("deadline %v, want the gap at 100 ms + 1 ns", d.Sub(t0))
	}
	c.Add(rules.FrameAudio, rules.Frame{At: at(90), RawLen: 3})
	c.Add(rules.FrameAudio, rules.Frame{At: at(180), RawLen: 3})
	if d, _ := c.Deadline(); !d.Equal(at(250)) {
		t.Fatalf("deadline %v, want the age at 250 ms", d.Sub(t0))
	}
}

func TestABatchOver64KiBIsSentAtOnce(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	c.SetCoalesce(500 * time.Millisecond)
	// Header 16 + 2 × (16 + 32000) = 64080 bytes; a third entry passes 65536.
	big := func(ms int) rules.Frame { return rules.Frame{At: at(ms), RawLen: 30000, ClaimLen: 2000} }
	c.Add(rules.FrameAudio, big(0))
	if s := c.Add(rules.FrameAudio, big(1)); s != (rules.Step{}) {
		t.Fatalf("64080 bytes flushed: %+v", s)
	}
	if s := c.Add(rules.FrameAudio, rules.Frame{At: at(2), RawLen: 3000}); s.After != rules.FlushSize {
		t.Fatalf("over 64 KiB: %+v, want a size flush", s)
	}
}

func TestClientTextIsABarrierAndCloseSendsWhatIsPending(t *testing.T) {
	t.Parallel()
	c := rules.NewCoalescer(16000)
	if c.Barrier(at(0)) != rules.FlushNone || c.Close(at(0)) != rules.FlushNone {
		t.Fatal("an empty batch was flushed")
	}
	c.Add(rules.FrameAudio, opus20(0))
	if got := c.Barrier(at(10)); got != rules.FlushBarrier || c.Pending() != 0 {
		t.Fatalf("Barrier = %v, want the pending batch sent before the text", got)
	}
	c.Add(rules.FrameAudio, opus20(20))
	if got := c.Close(at(30)); got != rules.FlushClose {
		t.Fatalf("Close = %v, want the pending batch sent before closing", got)
	}
	c.Add(rules.FrameAudio, opus20(40))
	if got := c.Barrier(at(141)); got != rules.FlushGap {
		t.Fatalf("Barrier after a pause = %v, want the overdue gap flush", got)
	}
}

func TestTinyAndFailedFramesFlushThePendingBatchAndTravelAlone(t *testing.T) {
	t.Parallel()
	for _, alone := range []struct {
		kind   rules.FrameKind
		reason rules.Flush
	}{{rules.FrameTiny, rules.FlushTiny}, {rules.FrameDecodeFailed, rules.FlushDecodeFailed}} {
		kind, reason := alone.kind, alone.reason
		c := rules.NewCoalescer(16000)
		if s := c.Add(kind, rules.Frame{At: at(0), RawLen: 1}); s.Before != rules.FlushNone || s.After != reason {
			t.Fatalf("%v alone: %+v", kind, s)
		}
		c.Add(rules.FrameAudio, opus20(10))
		if s := c.Add(kind, rules.Frame{At: at(20), RawLen: 1}); s.Before != reason || s.After != reason || c.Pending() != 0 {
			t.Fatalf("%v after audio: %+v with %d pending", kind, s, c.Pending())
		}
	}
}

func TestKindOfFollowsPythonsTinyThreshold(t *testing.T) {
	t.Parallel()
	cases := []struct {
		raw    int
		failed bool
		want   rules.FrameKind
	}{
		{0, false, rules.FrameTiny}, {2, false, rules.FrameTiny}, {2, true, rules.FrameTiny},
		{3, false, rules.FrameAudio}, {3, true, rules.FrameDecodeFailed},
	}
	for _, c := range cases {
		if got := rules.KindOf(c.raw, c.failed); got != c.want {
			t.Errorf("KindOf(%d, %v) = %v, want %v", c.raw, c.failed, got, c.want)
		}
	}
}
