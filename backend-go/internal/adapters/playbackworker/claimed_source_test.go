package playbackworker

import (
	"context"
	"encoding/json"
	"errors"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func TestVisibleClaimedSourceMatchesPythonWindows(t *testing.T) {
	s, want := fixture(t)
	source := s.recordings["r"]
	source["recording"] = false
	plan, err := pb.Snapshot("c", s.owner, s.recordings)
	if err != nil || len(plan.Parts) != 1 || len(plan.Parts[0].Windows) != 2 {
		t.Fatal("expected both clipped windows", err)
	}
	if got, digestErr := digest(plan.Material); digestErr != nil || got != want["fingerprint"] {
		t.Fatal("visibility changed the artifact identity", digestErr)
	}
	for _, key := range []string{"deleted", "is_locked", "v3_audio_erased", "v3_audio_purge_pending"} {
		for _, value := range []any{true, "true", int64(0)} {
			source[key] = value
			if blocked, blockedErr := pb.Snapshot("c", s.owner, s.recordings); blockedErr != nil || len(blocked.Parts) != 0 {
				t.Fatal(key, blockedErr)
			}
		}
		delete(source, key)
	}
	source["claims"] = []any{doc{"conversation_id": "other"}}
	plan, err = pb.Snapshot("c", s.owner, s.recordings)
	if err != nil || len(plan.Parts) != 0 {
		t.Fatal("unclaimed source", err)
	}
}

const sourceOwner = "uid-test-playback"

type failureMarker struct{ bucket *bucket }

func (m failureMarker) ForOwner(context.Context, apix.Call) api.PlaybackArtifacts { return m }

func (m failureMarker) Signed(context.Context, apix.Call, string, string, bool) (string, error) {
	return "", nil
}

func (m failureMarker) Failure(_ context.Context, c apix.Call, id, name, fingerprint string) (bool, string, error) {
	m.bucket.mu.Lock()
	defer m.bucket.mu.Unlock()
	marker := m.bucket.rows["playback/"+c.Tenant()+"/"+id+"/"+name+".unavailable"]
	return string(marker.data) == fingerprint+":chunks_missing", "", nil
}

// Poll with an absent source as the API does, run the task it actually
// queues, and read the worker's marker with the next poll's fingerprint.
func checkUnavailable(t *testing.T, s store, owner doc) {
	t.Helper()
	bucket := &bucket{rows: map[string]blob{}, t: t}
	server := httptest.NewServer(bucket)
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	f := &fake{}
	worker := f.worker()
	worker.auth = s
	worker.blobs = objects{client.Objects}
	rows := map[string]doc{"c": owner}
	ports := api.AudioPorts{Demand: true, Clock: worker.clock, Encode: encode, Artifacts: failureMarker{bucket}, Dispatch: f.Dispatch,
		Row: func(_ context.Context, _ apix.Call, id string, _ bool) (doc, error) {
			return rows[id], nil
		}}
	kit := apitest.Open(t, api.AudioURLsUnit(ports), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
	poll := func(want string) {
		t.Helper()
		req := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/sync/audio/c/urls", nil)
		req.Header.Set("Authorization", apitest.Bearer(sourceOwner))
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, req)
		var reply struct {
			Audio doc `json:"conversation_audio"`
		}
		if res.Code != 200 || json.Unmarshal(res.Body.Bytes(), &reply) != nil || reply.Audio["status"] != want {
			t.Fatalf("want %s, got %d %s", want, res.Code, res.Body)
		}
	}
	poll("pending")
	input := task(t, string(f.replacement), 0)
	input.UID = sourceOwner
	run(t, worker, input, 200, "dropped")
	if f.encoded != 0 {
		t.Fatal("refused source reached the encoder")
	}
	poll("unavailable")
}

func TestSourceAuthorityAtLoadAndRecheck(t *testing.T) {
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	j.UID = sourceOwner
	for _, hidden := range []bool{false, true} {
		bench := docstoretest.Open(t)
		s := store{Config{Docs: bench.Store, Redis: redistest.Open(t, os.Getenv), Stage: redistest.Unique(t, "dev"),
			CheckWrite: func(context.Context, string, string) error { return nil }, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
		data, _ := fixture(t)
		source := data.recordings["r"]
		source["recording"] = hidden
		source["record_lane_owner"] = "batch_live_v1"
		source["claims"] = []any{doc{"conversation_id": "c"}, doc{"conversation_id": "neighbor"}}
		put := func(key string, row doc) {
			t.Helper()
			if _, err := bench.Raw.Doc("users/"+j.UID+"/"+key).Set(t.Context(), row); err != nil {
				t.Fatal(err)
			}
		}
		put("conversations/c", data.owner)
		source["private_cloud_sync_enabled"] = false
		put("conversations/r", source)
		checkUnavailable(t, s, data.owner)
		source["private_cloud_sync_enabled"] = true
		put("conversations/r", source)
		snap, err := s.load(t.Context(), apitest.CallForTest(t, ""), j)
		if err != nil || snap.recordings["r"] == nil {
			t.Fatal("expected a playable source", err)
		}
		b := build{job: j, snapshot: snap}
		put("deleted_conversations/neighbor", doc{"id": "neighbor"})
		checkUnavailable(t, s, data.owner)
		err = bench.Store.FencedRead(t.Context(), tenant{j.UID, t.Context().Err}, j.UID, func(tx *docstore.Tx) error { return s.checkVersions(tx, &b) })
		if !errors.Is(err, errRetry) {
			t.Fatal("marker changed without a source edit", err)
		}
	}
}

func TestSourceReadFailureRefusesPlayback(t *testing.T) {
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	unavailable := errors.New("unavailable")
	for _, hidden := range []bool{false, true} {
		for collection, id := range map[string]string{"conversations": "r", "deleted_conversations": "neighbor"} {
			fail, err := docstore.Doc("users", "u", collection, id)
			if err != nil {
				t.Fatal(err)
			}
			get := func(ref docstore.Ref, dst any) (time.Time, error) {
				if ref == fail {
					return time.Time{}, unavailable
				}
				target, e := docstore.Doc("users", "u", "conversations", "r")
				if e != nil {
					return time.Time{}, e
				}
				if ref == target {
					row, ok := dst.(*doc)
					if !ok {
						t.Fatal("expected a source document")
					}
					*row = doc{"recording": hidden, "claims": []any{doc{"conversation_id": "c"}, doc{"conversation_id": "neighbor"}}}
					return time.Unix(1, 0), nil
				}
				return time.Time{}, nil
			}
			row, _, err := (store{}).readRow(get, j, "r")
			if row != nil || !errors.Is(err, unavailable) {
				t.Fatalf("recording=%t %s returned %v", hidden, collection, err)
			}
		}
	}
}
