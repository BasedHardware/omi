package pushdcustody

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"strconv"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PCMStorage shares a single optional codec slot across the process's sockets.
type PCMStorage struct {
	Clock   clock.Clock
	Enabled bool
	Observe func(PCMDecision)
	slot    sync.Mutex
}

// PCMDecision reports a single compact_pcm attempt, including both child timings.
type PCMDecision struct {
	Elapsed        time.Duration
	Result         string
	Input, Saved   int
	Encode, Decode PCMStage
}

// PCMStage records the subprocess outcome, wall time and its share of the deadline.
type PCMStage struct {
	Result           string
	Elapsed, Granted time.Duration
}

// flac returns nil to retain the original PCM whenever losslessness or savings
// cannot be verified within Python's shared 400 ms deadline.
func (p *PCMStorage) flac(ctx context.Context, pcm []byte, rate int) []byte {
	if p == nil {
		return nil
	}
	return p.compactUntil(ctx, pcm, rate, p.Clock.Now().Add(400*time.Millisecond))
}

func (p *PCMStorage) compactUntil(ctx context.Context, pcm []byte, rate int, deadline time.Time) []byte {
	d := PCMDecision{Result: "disabled"}
	if p.Observe != nil {
		start := p.Clock.Now()
		defer func() { d.Elapsed = p.Clock.Now().Sub(start); p.Observe(d) }()
	}
	switch {
	case !p.Enabled:
		return nil
	case len(pcm) < 32000 || len(pcm) > 16<<20 || len(pcm)%2 != 0:
		d.Result = "ineligible"
		return nil
	case !p.slot.TryLock():
		d.Result = "busy"
		return nil
	}
	defer p.slot.Unlock()
	d.Input = len(pcm)

	encoded := p.child(ctx, pcm, deadline.Add(-80*time.Millisecond), &d.Encode, &d, rate)
	if d.Encode.Result != "success" {
		return nil
	}
	if len(encoded) == 0 || len(encoded)*100 > len(pcm)*95 {
		d.Result = "not_smaller"
		return nil
	}
	decoded := p.child(ctx, encoded, deadline, &d.Decode, &d, rate)
	if d.Decode.Result != "success" {
		return nil
	}
	if !bytes.Equal(decoded, pcm) {
		d.Result = "mismatch"
		return nil
	}
	d.Result, d.Saved = "flac", len(pcm)-len(encoded)
	return encoded
}

func (p *PCMStorage) child(ctx context.Context, input []byte, until time.Time, stage *PCMStage, d *PCMDecision, rate int) []byte {
	start := p.Clock.Now()
	stage.Granted = until.Sub(start)
	if stage.Granted <= 0 {
		d.Result = "deadline"
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, stage.Granted)
	defer cancel()
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "1", "-protocol_whitelist", "pipe")
	if stage == &d.Encode {
		cmd.Args = append(cmd.Args, "-f", "s16le", "-ar", strconv.Itoa(rate), "-ac", "1", "-i", "pipe:0", "-map_metadata", "-1",
			"-fflags", "+bitexact", "-flags:a", "+bitexact", "-c:a", "flac", "-compression_level", "0", "-threads", "1", "-f", "flac", "pipe:1")
	} else {
		cmd.Args = append(cmd.Args, "-f", "flac", "-i", "pipe:0", "-f", "s16le", "-c:a", "pcm_s16le", "pipe:1")
	}
	cmd.Stdin = bytes.NewReader(input)
	var out bytes.Buffer
	cmd.Stdout = &out
	err := cmd.Run()
	stage.Elapsed = p.Clock.Now().Sub(start)
	switch {
	case errors.Is(ctx.Err(), context.DeadlineExceeded):
		d.Result, stage.Result = "deadline", "timeout"
	case err != nil:
		d.Result, stage.Result = "encoder_error", "error"
	default:
		stage.Result = "success"
		return out.Bytes()
	}
	return nil
}
