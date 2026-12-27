package syncstore

import (
	"bytes"
	"os/exec"
	"testing"
)

func TestCaptureFLAC(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("requires ffmpeg")
	}
	raw := bytes.Repeat([]byte{0, 1, 255, 254}, 320)
	encoder := exec.CommandContext(t.Context(), "ffmpeg", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", "-f", "flac", "pipe:1")
	encoder.Stdin = bytes.NewReader(raw)
	flac, err := encoder.Output()
	if err != nil {
		t.Fatal(err)
	}
	pcm, err := decodeFLAC(t.Context(), flac)
	if err != nil || !bytes.Equal(pcm, raw) {
		t.Fatalf("decoded %d bytes: %v", len(pcm), err)
	}
}
