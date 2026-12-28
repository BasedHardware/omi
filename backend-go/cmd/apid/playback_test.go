package main

import (
	"net/http/httptest"
	"strings"
	"testing"
)

func TestAudioRoutes(t *testing.T) {
	fs, uid, token := captureFixture(t)
	playbackEnv(t)
	t.Setenv("PLAYBACK_ON_DEMAND_ENABLED", "true")
	if _, err := fs.Raw.Doc("users/"+uid+"/conversations/c").Set(t.Context(), map[string]any{"id": "c"}); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		unit, method, path, body string
		code                     int
	}{
		{"audio-file", "GET", "/v1/sync/audio/{conversation_id}/{audio_file_id}", "Audio file not found in conversation", 404},
		{"audio-urls", "GET", "/v1/sync/audio/{conversation_id}/urls", `"audio_files":[]`, 200},
		{"audio-precache", "POST", "/v1/sync/audio/{conversation_id}/precache", `"status":"no_audio"`, 200},
	} {
		t.Run(tc.unit, func(t *testing.T) {
			b := &batch{}
			t.Cleanup(func() {
				if err := b.close(); err != nil {
					t.Error(err)
				}
			})
			opt := options{mode: ModeRoutes, names: []string{"synchttp-" + tc.unit}, writes: map[RouteKey]bool{{tc.method, tc.path}: true}}
			server, err := b.server(t.Context(), opt, registeredUnits())
			if err != nil {
				t.Fatal(err)
			}
			path := strings.ReplaceAll(tc.path, "{conversation_id}", "c")
			for range 2 {
				r := httptest.NewRequestWithContext(t.Context(), tc.method, path, nil)
				r.Header.Set("Authorization", "Bearer "+token)
				w := httptest.NewRecorder()
				server.Handler().ServeHTTP(w, r)
				if w.Code != tc.code || !strings.Contains(w.Body.String(), tc.body) {
					t.Fatalf("%s: %d %s", path, w.Code, w.Body)
				}
			}
		})
	}
}

func playbackEnv(t *testing.T) {
	t.Helper()
	t.Setenv("AUDIO_MERGE_DISPATCH_MODE", "cloud_tasks")
	t.Setenv("PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED", "true")
	t.Setenv("SYNC_TASKS_PROJECT", "demo-play")
	t.Setenv("SYNC_TASKS_LOCATION", "us-central1")
	t.Setenv("SYNC_TASKS_INVOKER_SA", "play@example.test")
	t.Setenv("AUDIO_MERGE_HANDLER_URL", "https://sync.example.test/v2/audio-merge-jobs/run")
	t.Setenv("AUDIO_MERGE_TASKS_QUEUE", "audio")
	t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", "demo-playback")
	t.Setenv("OMI_ENV_STAGE", "dev")
}
