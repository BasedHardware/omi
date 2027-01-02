package apidreplay

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestSpeakers(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers")
}

func TestSpeakerRestore(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "speakers-restore"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return speakerstail.Mounted(&speakerstailstore.Store{StageConversation: conversations.StageSyncBind, Reveal: storedcodec.RevealJSON, Docs: e.Docs, Codec: crypt.New(speechTestKey)})
	})
}
func TestSpeakerShown(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers-shown")
}

func TestSpeakerUnexpand(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers-unexpand")
}

func TestSpeakerDelete(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers-delete")
}

func TestSpeakerSample(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers-sample")
}

func TestSpeakerExtras(t *testing.T) {
	t.Parallel()
	replaySpeakers(t, "speakers-extra")
}

func replaySpeakers(t *testing.T, unit string) {
	t.Helper()
	records := pythonRecords(t)
	replay(t, unpackCases(t, unit), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store := replayMetadata(e)
		store.CheckGate = usercontentstore.CheckDestructiveGate
		store.StageConversation = conversations.StageSyncBind
		store.PrepareTitles = conversationviews.PrepareTitles
		if e.Variables["OMI_FLAGS_FIRESTORE_PROJECT"] == projectMark {
			flags := edgestore.NewFlags(edgestore.FlagsConfig{Docs: e.Docs}, e.Clock, e.Log)
			gate := syncreceipts.Gate{Snapshot: flags.Snapshot}
			store.FreeHistory = func(ctx context.Context, call apix.Call) (string, bool) {
				return gate.FreshPayload(ctx, call, historygate.Key, historygate.MaxFlagAge)
			}
		}
		store.Visible = func(row map[string]any, now time.Time) (bool, error) {
			return rowvisible.Visible(row, readmodel.Visibility{Now: now})
		}
		return speakers.Mounted(store, speakerstore.NewProfile(speechObjects(t, e.Objects, "speaker-fixture"), e.Redis), e.Clock)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

// Exercise the GCS client against a loopback provider backed by the seeded files.
func speechObjects(t *testing.T, objects map[string]any, bucket string) speakerstore.Objects {
	t.Helper()
	root := t.TempDir()
	for name := range objects {
		if !filepath.IsLocal(name) {
			t.Fatal("invalid fixture path")
		}
		file := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(file), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(file, []byte("sample"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		base := "/b/" + bucket + "/o"
		if r.URL.Path == base {
			prefix := r.URL.Query().Get("prefix")
			files, err := os.ReadDir(filepath.Join(root, bucket, prefix))
			if err != nil && !os.IsNotExist(err) {
				t.Error(err)
			}
			var page storage.Objects
			for _, file := range files {
				page.Items = append(page.Items, &storage.Object{Name: prefix + file.Name()})
			}
			if err = json.NewEncoder(w).Encode(page); err != nil {
				t.Error(err)
			}
			return
		}
		path := strings.TrimPrefix(r.URL.Path, base+"/")
		if _, err := os.Stat(filepath.Join(root, bucket, path)); err != nil {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if r.Method == http.MethodDelete {
			if err := os.Remove(filepath.Join(root, bucket, path)); err != nil {
				t.Error(err)
			}
			delete(objects, bucket+"/"+path)
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if err := json.NewEncoder(w).Encode(storage.Object{Name: path}); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := storage.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return speechBucket{speakerstore.GCSObjects{Storage: client, Bucket: bucket, Clock: clock.Fixed{}}}
}

type speechBucket struct{ speakerstore.GCSObjects }

// Match the synthetic signer used by testing/e2e/fakes/storage.py.
func (b speechBucket) SignGET(_ context.Context, path string, _ time.Duration) (string, error) {
	return "https://fake-gcs.local/" + b.Bucket + "/" + path + "?signed=1", nil
}

func replayMetadata(e env) *speakerstore.Store {
	store := speakerstore.New(e.Docs, true)
	store.Clock = e.Clock
	store.Codec = crypt.New(speechTestKey)
	store.Reveal = storedcodec.RevealJSON
	return store
}
