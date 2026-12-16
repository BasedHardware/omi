package playbackworker

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"time"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Encoder consumes mono 16 kHz little-endian PCM16.
type Encoder interface {
	Encode(context.Context, []byte) ([]byte, error)
}

type ffmpeg struct{}

// NewEncoder probes the exact encoder and muxer before worker registration.
// No shell, task-supplied arguments, files, or user identifiers enter the command.
func NewEncoder(ctx context.Context) (Encoder, error) {
	probe, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	e := ffmpeg{}
	if _, err := e.Encode(probe, make([]byte, 3200)); err != nil {
		return nil, err
	}
	return e, nil
}

func (ffmpeg) Encode(ctx context.Context, pcm []byte) ([]byte, error) {
	if len(pcm) == 0 || len(pcm)%2 != 0 || len(pcm) > pb.Limit {
		return nil, pb.ErrInvalid
	}
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "48k", "-threads", "1", "-f", "mp3", "pipe:1")
	cmd.Stdin = bytes.NewReader(pcm)
	var out bytes.Buffer
	cmd.Stdout = &out
	if err := cmd.Run(); err != nil || out.Len() == 0 {
		return nil, errors.New("playback: mp3 encode failed")
	}
	return out.Bytes(), nil
}
