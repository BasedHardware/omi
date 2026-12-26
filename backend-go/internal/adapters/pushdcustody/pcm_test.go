package pushdcustody

import (
	"bytes"
	"crypto/sha256"
	"crypto/sha3"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestPythonPCMStorage(t *testing.T) {
	data, err := os.ReadFile("../../../cmd/pushd/testdata/codec.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Mode           string `json:"mode"`
		Representation string `json:"representation"`
		SHA256         string `json:"sha256"`
		Size           int    `json:"size"`
		Stored         int    `json:"stored"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 7 {
		t.Fatalf("fixture: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Mode, func(t *testing.T) {
			if _, err := exec.LookPath("ffmpeg"); errors.Is(err, exec.ErrNotFound) && (tc.Mode == "flac" || tc.Mode == "not_smaller") {
				t.Skip("needs a real encoder")
			}
			var d PCMDecision
			p := &PCMStorage{Clock: clock.System{}, Enabled: tc.Mode != "disabled", Observe: func(result PCMDecision) { d = result }}
			pcm := bytes.Repeat([]byte("AB"), tc.Size/2)
			if tc.Mode == "not_smaller" {
				pcm = sha3.SumSHAKE256([]byte("noise"), tc.Size)
			}
			if tc.Mode == "encoder_error" {
				t.Setenv("PATH", "")
			}
			if tc.Mode == "busy" {
				p.slot.Lock()
				defer p.slot.Unlock()
			}
			var raw []byte
			switch tc.Mode {
			case "deadline":
				raw = p.compactUntil(t.Context(), pcm, 16000, time.Now())
			case "flac", "not_smaller":
				// Compare bitexact output independently of the runner's scheduling latency.
				raw = p.compactUntil(t.Context(), pcm, 16000, time.Now().Add(5*time.Second))
			default:
				raw = p.flac(t.Context(), pcm, 16000)
			}
			codec := "flac"
			if raw == nil {
				raw, codec = pcm, "pcm16"
			}
			if tc.Mode == "flac" && d.Result == tc.Mode && os.Getenv("CI") == "" {
				return // Lossless was proved by decoding; the bytes depend on the ffmpeg release CI pins.
			}
			if d.Result != tc.Mode || codec != tc.Representation || len(raw) != tc.Stored || fmt.Sprintf("%x", sha256.Sum256(raw)) != tc.SHA256 {
				t.Fatalf("Go %v, %s %d bytes, Python %+v", d, codec, len(raw), tc)
			}
		})
	}
}
