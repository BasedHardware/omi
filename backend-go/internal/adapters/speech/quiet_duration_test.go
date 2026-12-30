package speech

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestEmptyReplyDuration(t *testing.T) {
	for _, tc := range []struct {
		name, raw string
		enough    bool
	}{
		{"missing", "", false}, {"zero", "0", false}, {"negative", "-1", false},
		{"not numeric", `"10000"`, false}, {"null", "null", false}, {"overflow", "1e999", false},
		{"short", "9400", false}, {"boundary", "9500", true}, {"exact", "10000", true}, {"longer", "10015", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			duration := func(key string) string {
				if tc.raw == "" {
					return ""
				}
				return fmt.Sprintf(`,"%s":%s`, key, tc.raw)
			}
			modulate, err := parseReply([]byte(`{"text":"","utterances":[]`+duration("duration_ms")+`}`), "ja")
			if err != nil || modulate.CoversAudio(10) != tc.enough {
				t.Fatal("Modulate", modulate.AudioDurationMS, err)
			}
			if !tc.enough && modulate.AudioDurationMS == 0 && modulate.CoversAudio(0.1) {
				t.Fatal("missing length accepted for short clip")
			}
			// Even a queued response claiming the full duration is insufficient.
			// A resumed job reads only the normal job status and transcript.
			const path = "/transcriptions/6d644ac2-4406-4c0c-9216-f42c460f3138"
			var reads atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body string
				switch reads.Add(1) {
				case 1:
					body = `{"status":"processing","audio_duration_ms":10000}`
				case 2:
					body = `{"status":"completed"` + duration("audio_duration_ms") + `}`
				case 3:
					body = `{"text":"","tokens":[]}`
				default:
					t.Error("extra call")
				}
				if r.Method != http.MethodGet || (r.URL.Path != path && r.URL.Path != path+"/transcript") {
					t.Error("unexpected call")
				}
				if _, writeErr := w.Write([]byte(body)); writeErr != nil {
					t.Error(writeErr)
				}
			}))
			defer server.Close()
			client := &ReservedSoniox{origin: server.URL, http: server.Client(), clock: clock.Fixed{}}
			soniox, err := client.resumeJob(t.Context(), t.Context(), Request{Job: path, Language: "ja"})
			if err != nil || reads.Load() != 3 || soniox.CoversAudio(10) != tc.enough {
				t.Fatal("Soniox", soniox.AudioDurationMS, reads.Load(), err)
			}
		})
	}
}
