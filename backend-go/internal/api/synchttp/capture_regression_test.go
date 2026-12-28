package synchttp

import (
	"context"
	"encoding/json"
	"io"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestReceiptWaitBadJSON(t *testing.T) {
	for _, tc := range []struct{ body, loc string }{
		{`{"job_ids":["a"]} trailing`, `["body",18]`},
		{`{`, `["body",0]`},
		{`{} x`, `["body",3]`},
		{`{"job_ids":["a"]`, `["body",16]`},
	} {
		_, _, o := waitFields([]byte(tc.body))
		b, err := json.Marshal(o.Body)
		if err != nil || o.Status != 422 || !strings.Contains(string(b), tc.loc) {
			t.Errorf("%s: %s", tc.body, b)
		}
	}
}

func TestPythonRanges(t *testing.T) {
	for _, s := range []string{"bytes=0-99999999999999999999", "bytes=-99999999999999999999", "bytes=0-1_0"} {
		if a, b, ok := byteRange(s, 10); !ok || a != 0 || b != 10 {
			t.Errorf("%s: %d %d %t", s, a, b, ok)
		}
	}
}

func TestBatchMetadataRepair(t *testing.T) {
	for _, tc := range []struct {
		path, owner, reason string
		fast                bool
	}{
		{"urls", "batch_sync_v1", "playback_repair", true},
		{"urls", "batch_live_v1", "playback_repair", true},
		{"urls", "batch_sync_v1", "", false},
		{"urls", "other", "", true},
		{"a?format=pcm", "batch_live_v1", "flac_unavailable", true},
	} {
		p := AudioPorts{CloseFastPath: tc.fast, Row: func(context.Context, apix.Call, string, bool) (fields, error) {
			row := fields{"record_lane_owner": tc.owner}
			if tc.path != "urls" {
				row["audio_files"] = []any{fields{"id": "a", "chunk_timestamps": []any{1.0}}}
			}
			return row, nil
		}}
		unit := AudioURLsUnit(p)
		if tc.path != "urls" {
			unit = AudioFileUnit(FilePorts{AudioPorts: p, PCM: func(context.Context, apix.Call, string, []any) (io.ReadCloser, int64, error) {
				return nil, 0, ErrFLACUnavailable
			}})
		}
		kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
		r := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/sync/audio/c/"+tc.path, nil)
		r.Header.Set("Authorization", apitest.Bearer("uid-test-playback"))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if tc.reason == "" {
			if w.Code != 200 {
				t.Errorf("unexpected refusal: %d %s", w.Code, w.Body)
			}
			continue
		}
		if w.Code != 503 || w.Header().Get("Retry-After") != "30" || !json.Valid(w.Body.Bytes()) || !strings.Contains(string(kit.Logs()), tc.reason) {
			t.Errorf("%s: %d %s %s", tc.reason, w.Code, w.Body, kit.Logs())
		}
	}
}
