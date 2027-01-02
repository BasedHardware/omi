package apidreplay

import (
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestVoiceMatches(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "speakers-matches"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s := replayMetadata(e)
		s.MatchThreshold = .5
		s.Visible = func(row map[string]any, now time.Time) (bool, error) {
			return rowvisible.Visible(row, readmodel.Visibility{Now: now})
		}
		s.EmbeddingBucket = "voice-fixture"
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			key := "voice-fixture/" + strings.TrimPrefix(r.URL.Path, "/b/voice-fixture/o/")
			obj, ok := e.Objects[key].(map[string]any)
			if !ok {
				http.NotFound(w, r)
				return
			}
			encoded, valid := obj["base64"].(string)
			if !valid {
				t.Error("expected base64 cache")
				return
			}
			data, err := base64.StdEncoding.DecodeString(encoded)
			if err != nil {
				t.Error(err)
			}
			if _, writeErr := w.Write(data); writeErr != nil {
				t.Error(writeErr)
			}
		}))
		t.Cleanup(server.Close)
		s.EmbeddingStorage = func() (*storage.Service, error) {
			return storage.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
		}
		return speakerstail.Mounted(&speakerstailstore.Store{History: s.VoiceMatches})
	})
}

func TestVoiceSettings(t *testing.T) {
	// Only speakers-settings-one intermittently missed both Redis writes in parallel.
	// Run it inline while the other cases wait for this parent to return.
	begin := func(t *testing.T) {
		if !strings.HasSuffix(t.Name(), "/speakers-settings-one") {
			t.Parallel()
		}
	}
	replayCases(t, unpackCases(t, "speakers-settings"), begin, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s := replayMetadata(e)
		s.CheckGate = usercontentstore.CheckDestructiveGate
		s.StageConversation = conversations.StageSyncBind
		return speakerstail.Mounted(&speakerstailstore.Store{Clock: e.Clock, Docs: e.Docs, CheckGate: s.CheckGate, Scrub: s.ScrubTranscript})
	}, nil)
	t.Parallel() // Release the remaining cases alongside the package's parallel tests.
}
