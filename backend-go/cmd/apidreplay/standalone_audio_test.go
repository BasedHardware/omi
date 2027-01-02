package apidreplay

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestStandaloneAudioDenied(t *testing.T) {
	b := docstoretest.Open(t)
	ports := synchttp.AudioPorts{Row: syncstore.PlaybackRow(b.Store, playbackwire.Allows, nil)}
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}
	urls := apitest.Open(t, synchttp.AudioURLsUnit(ports), deps)
	file := apitest.Open(t, synchttp.AudioFileUnit(synchttp.FilePorts{AudioPorts: ports, PCM: func(context.Context, apix.Call, string, []any) (io.ReadCloser, int64, error) {
		t.Error("blocked request reached PCM storage")
		return nil, 0, nil
	}}), deps)
	at := time.Unix(1000, 0).UTC()
	cut := []any{map[string]any{"start": at, "end": at.Add(time.Second)}}
	for _, key := range []string{"send_blocked_spans", "deleted_spans"} {
		t.Run(key, func(t *testing.T) {
			for _, row := range []map[string]any{
				{key: cut},
				{key: cut, "id": "plain", "started_at": at, "created_at": at, "audio_files": []any{map[string]any{"id": "original", "chunk_timestamps": []any{1000.}}}},
			} {
				if _, err := b.Raw.Doc("users/owner/conversations/plain").Set(t.Context(), row); err != nil {
					t.Fatal(err)
				}
				for endpoint, h := range map[string]http.Handler{"urls": urls.Handler(), "original?format=pcm": file.Handler()} {
					req := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/sync/audio/plain/"+endpoint, nil)
					req.Header.Set("Authorization", apitest.Bearer("owner"))
					res := httptest.NewRecorder()
					h.ServeHTTP(res, req)
					if res.Code != 404 || res.Header().Get("Content-Type") != "application/json" {
						t.Errorf("%s: %d %s", endpoint, res.Code, res.Body)
					}
				}
			}
		})
	}
}
