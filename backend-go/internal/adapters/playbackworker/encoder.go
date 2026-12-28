package playbackworker

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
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
// No shell, task-supplied arguments, filenames, or user identifiers enter the command.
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
	// The MP3 muxer must seek back to write the encoder delay and end
	// padding. Unlink the private descriptor before sending any audio.
	out, err := privateAudioFile()
	if err != nil {
		return nil, err
	}
	data, err := encodeFile(ctx, pcm, out)
	return data, errors.Join(err, out.Close())
}

func encodeFile(ctx context.Context, pcm []byte, out *os.File) ([]byte, error) {
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0",
		"-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "48k", "-threads", "1", "-f", "mp3", "-y", "/dev/fd/1")
	cmd.Stdin = bytes.NewReader(pcm)
	cmd.Stdout = out
	if err := cmd.Run(); err != nil {
		return nil, errors.New("playback: mp3 encode failed")
	}
	if _, err := out.Seek(0, io.SeekStart); err != nil {
		return nil, err
	}
	data, err := io.ReadAll(io.LimitReader(out, pb.Limit/4+1))
	if err != nil || len(data) == 0 || len(data) > pb.Limit/4 {
		return nil, pb.ErrInvalid
	}
	return data, nil
}

func privateAudioFile() (*os.File, error) {
	out, err := os.CreateTemp("", "playback-*")
	if err != nil {
		return nil, err
	}
	if err = os.Remove(out.Name()); err != nil {
		return nil, errors.Join(err, out.Close())
	}
	return out, nil
}
