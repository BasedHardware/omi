//go:build cgo && libopus

package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	pw "github.com/BasedHardware/omi/backend-go/internal/adapters/playbackworker"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func TestOpusSilence(t *testing.T) {
	data := []byte{3, 0, 0, 0, 0xf8, 0xff, 0xfe}
	sum := sha256.Sum256(data)
	o := &gcs.Object{Name: "raw-live/u/r/p/audio.bin", Generation: 7, Size: uint64(len(data)), Metadata: map[string]string{
		"codec": "opus", "format": "omi-wal-uint32le-opus-v1", "sample_rate": "16000", "channels": "1", "capture_start": "10", "capture_end": "10.02", "gap_count": "0", "sha256": hex.EncodeToString(sum[:]),
	}}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if q.Get("alt") == "media" {
			if q.Get("ifGenerationMatch") != "7" {
				t.Error("read without generation")
			}
			if _, err := w.Write(data); err != nil {
				t.Error(err)
			}
			return
		}
		var list gcs.Objects
		if q.Get("prefix") == "raw-live/u/r/" {
			list.Items = []*gcs.Object{o}
		}
		if err := json.NewEncoder(w).Encode(list); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	s := pw.Chunks{Objects: client.Objects, Buckets: func(string) []string { return []string{"private"} }, RawEnabled: func(string) bool { return true }, Opus: func(rate int) (pw.Decoder, error) { return opusdec.NewOpus(rate) }}
	got, err := s.PCM(t.Context(), "u", pb.Part{Recording: "r", File: pb.Doc{"chunk_timestamps": []any{10.0}}})
	if err != nil || !bytes.Equal(got, make([]byte, 640)) {
		t.Fatal(len(got), err)
	}
}
