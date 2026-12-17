package playbackworker

import (
	"bytes"
	"encoding/binary"
	"errors"
	"os/exec"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

type packetDecoder struct{ n int }

func (d *packetDecoder) Decode(dst, packet []byte) ([]byte, error) {
	d.n++
	return append(dst, packet[0], 0), nil
}
func (*packetDecoder) Close() error { return nil }

func TestFramedWAL(t *testing.T) {
	var data []byte
	var rows []frame
	for i, n := range []int{1, 0, 1} {
		packet := []byte{byte(i + 1)}
		offset := len(data)
		data = binary.LittleEndian.AppendUint32(data, 1)
		data = append(data, packet...)
		rows = append(rows, frame{Samples: &n, Offset: &offset, Bytes: 5, SHA: checksum(packet)})
	}
	d := &packetDecoder{}
	s := Chunks{Opus: func(int) (Decoder, error) { return d, nil }}
	pcm, err := s.wal(data, rows, 16000)
	if err != nil || d.n != 2 || !bytes.Equal(pcm, []byte{1, 0, 3, 0}) {
		t.Fatal(pcm, err)
	}
	data[9]++
	if _, err = s.wal(data, rows, 16000); !errors.Is(err, pb.ErrInvalid) {
		t.Fatal("zero-sample packet digest ignored")
	}
	if _, err = s.wal(data[:4], nil, 16000); !errors.Is(err, pb.ErrInvalid) {
		t.Fatal("short packet accepted")
	}
}

func TestPCM8Capture(t *testing.T) {
	c := chunk{obj: &gcs.Object{Metadata: map[string]string{"codec": "pcm8", "format": "pcm8-u8"}}}
	pcm, err := (Chunks{}).capture(t.Context(), []byte{0, 128, 255}, c, 8000)
	if err != nil {
		t.Fatal(err)
	}
	got, err := resample(pcm, 8000, 5)
	if err != nil || !bytes.Equal(got, []byte{0, 128, 0, 192, 0, 0, 128, 63, 0, 127}) {
		t.Fatal(got, err)
	}
	if _, err = resample(pcm, 8000, 8); !errors.Is(err, pb.ErrInvalid) {
		t.Fatal("coverage mismatch")
	}
}

func TestCompressedCapture(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); errors.Is(err, exec.ErrNotFound) {
		t.Skip("real FFmpeg decoder smoke")
	}
	pcm := bytes.Repeat([]byte{1, 0, 3, 0}, 2048)
	for _, format := range []string{"flac", "adts"} {
		cmd := exec.CommandContext(t.Context(), "ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", "-f", format, "pipe:1")
		cmd.Stdin = bytes.NewReader(pcm)
		data, err := cmd.Output()
		if err != nil {
			t.Fatal(err)
		}
		m := map[string]string{"codec": "flac", "format": "flac"}
		if format == "adts" {
			m["codec"], m["format"] = "aac", "aac-adts"
		}
		c := chunk{obj: &gcs.Object{Metadata: m}}
		out, err := (Chunks{AAC: true}).capture(t.Context(), data, c, 16000)
		if err != nil || len(out) < len(pcm) || format == "flac" && !bytes.Equal(pcm, out) {
			t.Fatal(format, len(out), err)
		}
		if format == "adts" {
			if _, e := (Chunks{}).capture(t.Context(), data, c, 16000); e == nil {
				t.Fatal("AAC selected by default")
			}
		}
	}
}

func TestSchemaRetries(t *testing.T) {
	s, _ := fixture(t)
	for _, payload := range []string{v1, v2} {
		snap := s
		if payload == v1 {
			snap = snapshot{owner: doc{"audio_files": s.recordings["r"]["audio_files"]}}
		}
		f := &fake{snapshot: snap, locked: errLocked}
		w := f.worker()
		run(t, w, task(t, payload, 0), 409, "locked")
		if f.released != 0 || f.encoded != 0 {
			t.Fatal(f)
		}
		f.locked = nil
		f.validateErr = errRetry
		run(t, w, task(t, payload, 1), 503, "retry")
		f.validateErr = ErrChanged
		f.errorMarker = errRetry
		run(t, w, task(t, payload, 2), 503, "retry")
		f.errorMarker = nil
		run(t, w, task(t, payload, 3), 200, "unavailable")
		if f.released != 3 || f.published != 0 || f.stamped != 0 || f.marker != "source_changed" {
			t.Fatal(f)
		}
		f.validateErr = ErrDestructive
		f.queueErr = errRetry
		run(t, w, task(t, payload, 3), 500, "retry")
		run(t, w, task(t, payload, 4), 200, "failed_final")
		if f.marker != "merge_failed" {
			t.Fatal(f)
		}
	}
}
