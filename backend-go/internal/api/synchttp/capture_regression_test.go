package synchttp

import (
	"context"
	"encoding/json"
	"io"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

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

type cachedPlayback struct{}

func (cachedPlayback) Failure(context.Context, apix.Call, string, string, string) (bool, string, error) {
	return false, "", nil
}

func (a cachedPlayback) ForOwner(context.Context, apix.Call) PlaybackArtifacts { return a }
func (cachedPlayback) Signed(_ context.Context, _ apix.Call, _, key string, _ bool) (string, error) {
	return "cached-" + key, nil
}

func TestDamagedPlayback(t *testing.T) {
	var queued []string
	p := AudioPorts{Artifacts: cachedPlayback{}, Encode: json.Marshal, Row: func(context.Context, apix.Call, string, bool) (fields, error) {
		return fields{"id": "c", "audio_files": []any{
			fields{"id": "bad", "chunk_spans": "z1:bad", "chunk_timestamps": []any{1.0}, "duration": 1.0},
			fields{"id": "good", "chunk_timestamps": []any{2.0}, "duration": 1.0},
		}}, nil
	}, Dispatch: func(_ context.Context, _ apix.Call, key string, _ []byte, _ time.Time) (bool, error) {
		queued = append(queued, key)
		return true, nil
	}}
	for _, tc := range []struct {
		unit         apix.Unit
		method, path string
		status       int
		want         string
	}{
		{AudioURLsUnit(p), "GET", "urls", 200, "cached-good"},
		{PrecacheUnit(p), "POST", "precache", 200, "started"},
		{AudioFileUnit(FilePorts{AudioPorts: p}), "GET", "bad", 202, "unavailable"},
	} {
		kit := apitest.Open(t, tc.unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
		r := httptest.NewRequestWithContext(t.Context(), tc.method, "/v1/sync/audio/c/"+tc.path, nil)
		r.Header.Set("Authorization", apitest.Bearer("uid-test-playback"))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if w.Code != tc.status || !strings.Contains(w.Body.String(), tc.want) || tc.path == "urls" && strings.Count(w.Body.String(), "unavailable") != 2 {
			t.Errorf("%s: %d %s", tc.path, w.Code, w.Body)
		}
	}
	if len(queued) != 1 || queued[0] != "am-c-good" {
		t.Fatal(queued)
	}
}

func TestDamagedAliasSourceDoesNotSignItsWholeRecording(t *testing.T) {
	bad := fields{"id": "bad", "chunk_spans": "z1:bad", "chunk_timestamps": []any{1.0}}
	good := fields{"id": "good", "chunk_timestamps": []any{2.0}, "started_at": time.Unix(2, 0)}
	card := fields{"id": "c", "started_at": time.Unix(1, 0), "audio_files": []any{fields{"id": "bad", "recording_id": "r"}, fields{"id": "good", "recording_id": "r"}},
		"recording_pieces": []any{fields{"recording_id": "r", "audio_file_id": "bad", "start": 0.0, "end": 1.0}, fields{"recording_id": "r", "audio_file_id": "good", "start": 0.0, "end": 1.0}}}
	recording := fields{"recording": true, "claims": []any{fields{"conversation_id": "c"}}, "audio_files": []any{bad, good}}
	p := AudioPorts{Artifacts: cachedPlayback{}, Encode: json.Marshal, Row: func(_ context.Context, _ apix.Call, id string, _ bool) (fields, error) {
		if id == "c" {
			return card, nil
		}
		return recording, nil
	}, Dispatch: func(context.Context, apix.Call, string, []byte, time.Time) (bool, error) { return true, nil }}
	c := apitest.CallForTest(t, "u")
	o, err := p.urls(t.Context(), c, "c", card)
	body, marshalErr := json.Marshal(o.Body)
	if err != nil || marshalErr != nil || strings.Count(string(body), "unavailable") != 1 || !strings.Contains(string(body), "pending") {
		t.Fatal(string(body), err, marshalErr)
	}
	files, filesOK := recording["audio_files"].([]any)
	aliases, aliasesOK := card["audio_files"].([]any)
	pieces, piecesOK := card["recording_pieces"].([]any)
	if !filesOK || !aliasesOK || !piecesOK {
		t.Fatal("missing recording files, aliases or pieces")
	}
	recording["audio_files"] = append(files, fields{"id": "more", "chunk_timestamps": []any{3.0}, "started_at": time.Unix(3, 0)})
	card["audio_files"] = append(aliases, fields{"id": "more", "recording_id": "r"})
	card["recording_pieces"] = append(pieces, fields{"recording_id": "r", "audio_file_id": "more", "start": 0.0, "end": 1.0})
	fp, err := p.pieceFingerprint(t.Context(), c, "c", card, &playbackWindows{})
	if err != nil {
		t.Fatal(err)
	}
	card["conversation_audio_artifact_fingerprint"] = fp
	card["conversation_audio"] = fields{"audio_files_fingerprint": fp, "spans": []any{fields{"file_id": "good", "wall_offset": 1.0, "artifact_offset": 0.0, "len": 1.0}}}
	o, err = p.urls(t.Context(), c, "c", card)
	body, marshalErr = json.Marshal(o.Body)
	if err != nil || marshalErr != nil || strings.Count(string(body), "cached-conversation-") != 1 || !strings.Contains(string(body), "artifact_offset") {
		t.Fatal(string(body), err, marshalErr)
	}
	card["recording_pieces"] = []any{}
	card["audio_files"] = []any{fields{"id": "bad", "recording_id": "r", "chunk_spans": "z1:bad"}}
	o, err = p.urls(t.Context(), c, "c", card)
	body, marshalErr = json.Marshal(o.Body)
	if err != nil || marshalErr != nil || strings.Count(string(body), "unavailable") != 2 {
		t.Fatal(string(body), err, marshalErr)
	}
}
