package apidreplay

import (
	"bytes"
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type audioCase struct {
	ID    string `json:"id"`
	Given struct {
		Rule struct {
			Active  bool    `json:"active"`
			Rollout float64 `json:"rollout_percentage"`
			Payload string  `json:"payload"`
		} `json:"rule"`
		Env       map[string]string `json:"env"`
		Providers []struct {
			Lane  string `json:"lane"`
			Match struct {
				Path  string            `json:"path"`
				Query map[string]string `json:"query"`
			} `json:"match"`
			Respond struct {
				Status int             `json:"status"`
				JSON   json.RawMessage `json:"json"`
				Bytes  []byte          `json:"base64"`
			} `json:"respond"`
		} `json:"providers"`
	} `json:"given"`
	Then struct {
		Effects []struct {
			Path   string         `json:"path"`
			Method string         `json:"method"`
			Digest string         `json:"body_sha256"`
			Lane   string         `json:"lane"`
			Task   map[string]any `json:"task"`
		} `json:"effects"`
	} `json:"then"`
}

func TestAudioURLs(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "audio-urls"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return synchttp.AudioURLsUnit(audioPorts(t, e))
	})
}

func TestAudioPrecache(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "audio-precache"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		p := audioPorts(t, e)
		return synchttp.PrecacheUnit(p)
	})
}

func checkAudioTask(t *testing.T, r *http.Request, want map[string]any) {
	t.Helper()
	var req struct {
		Task map[string]any `json:"task"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		t.Error(err)
		return
	}
	request, ok := req.Task["httpRequest"].(map[string]any)
	if !ok {
		t.Error("no HTTP request")
		return
	}
	encoded, ok := request["body"].(string)
	if !ok {
		t.Error("no payload")
		return
	}
	raw, err := base64.StdEncoding.DecodeString(encoded)
	var body any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err != nil || decoder.Decode(&body) != nil {
		t.Error("bad task body")
		return
	}
	request["body"] = body
	if request["httpMethod"] == "POST" {
		request["httpMethod"] = float64(1)
	}
	if !same(t, req.Task, want) {
		t.Errorf("task %s, Python %s", compact(t, req.Task), compact(t, want))
	}
}

func (f audioCase) server(t *testing.T) *httptest.Server {
	t.Helper()
	if strings.HasPrefix(f.ID, "synchttp-audio-file-pcm") || strings.HasPrefix(f.ID, "synchttp-audio-file-ondemand-pcm") {
		return f.pcmServer(t)
	}
	var mu sync.Mutex
	n := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		path := r.URL.EscapedPath()
		if r.URL.Query().Get("alt") == "media" {
			path = "/download" + path
		}
		if n >= len(f.Then.Effects) {
			t.Errorf("extra provider call %s", path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		want := f.Then.Effects[n]
		n++
		if path != want.Path || r.Method != want.Method {
			t.Errorf("provider call %d: %s %s, Python %s %s", n, r.Method, path, want.Method, want.Path)
		}
		if want.Lane == "audio.sign" {
			var req struct {
				Payload []byte `json:"payload"`
			}
			if err := json.NewDecoder(r.Body).Decode(&req); err != nil || fmt.Sprintf("%x", sha256.Sum256(req.Payload)) != want.Digest {
				t.Error("signing input differs from Python")
			}
			if _, err := w.Write([]byte(`{"signedBlob":"dGVzdA=="}`)); err != nil {
				t.Error(err)
			}
			return
		}
		if want.Task != nil {
			checkAudioTask(t, r, want.Task)
		}
		for _, row := range f.Given.Providers {
			if row.Match.Path == path || row.Lane == "audio.missing" && r.Method == http.MethodGet {
				for key, value := range row.Match.Query {
					if r.URL.Query().Get(key) != value {
						t.Errorf("query mismatch %s", key)
					}
				}
				if row.Respond.Status != 0 {
					w.WriteHeader(row.Respond.Status)
				}
				b := row.Respond.JSON
				if row.Respond.Bytes != nil {
					b = row.Respond.Bytes
				}
				if _, err := w.Write(b); err != nil {
					t.Error(err)
				}
				return
			}
		}
		t.Errorf("missing provider response %s", path)
		w.WriteHeader(http.StatusBadRequest)
	}))
	t.Cleanup(func() {
		srv.Close()
		if n != len(f.Then.Effects) {
			t.Errorf("provider calls %d, Python %d", n, len(f.Then.Effects))
		}
	})
	return srv
}

func audioPorts(t *testing.T, e env) synchttp.AudioPorts {
	t.Helper()
	var f audioCase
	decoder := json.NewDecoder(bytes.NewReader(e.Raw))
	decoder.UseNumber()
	if err := decoder.Decode(&f); err != nil {
		t.Fatal(err)
	}
	srv := f.server(t)
	v := f.Given.Env
	d, err := cloudtasks.New(cloudtasks.Config{Endpoint: cloudhttp.Config{HTTP: srv.Client(), BaseURL: srv.URL, Timeout: 5 * time.Second}, Token: func(context.Context) (string, error) { return "synthetic", nil }, Target: v["AUDIO_MERGE_HANDLER_URL"], Project: v["SYNC_TASKS_PROJECT"], Location: v["SYNC_TASKS_LOCATION"], Queue: v["AUDIO_MERGE_TASKS_QUEUE"], ServiceAccount: v["SYNC_TASKS_INVOKER_SA"]})
	if err != nil {
		t.Fatal(err)
	}
	g, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	iam, err := iamcredentials.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/"))
	if err != nil {
		t.Fatal(err)
	}
	percent := 0.0
	var stage string
	demand, cache := playbackwire.PlaybackModes(func(k string) string { return v[k] })
	if cache {
		stage = cmp.Or(v["OMI_ENV_STAGE"], "local")
		percent, err = strconv.ParseFloat(v["AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT"], 64)
		if err != nil {
			t.Fatal(err)
		}
	}
	objects := syncstore.Artifacts{Docs: e.Docs, RegionalStage: stage, Objects: g.Objects, Clock: e.Clock, Redis: e.Redis, Bucket: v["BUCKET_PRIVATE_CLOUD_SYNC"], Derived: v["BUCKET_AUDIO_DERIVED"], RegionalPercent: percent, Recovery: v["PLAYBACK_MANIFEST_RECOVERY_ENABLED"] != "false",
		Sign: func(ctx context.Context, _ apix.Call, bucket, path string) (string, error) {
			return (speakerstore.GCSObjects{IAM: iam, Bucket: bucket, SignerEmail: "audio@example.test", Clock: e.Clock}).SignGET(ctx, path, time.Hour)
		}}
	gate := syncreceipts.Gate{Snapshot: func(context.Context, apix.Call) rules.FlagSnapshot {
		r := f.Given.Rule
		return rules.FlagSnapshot{Loaded: true, Configured: true, Rules: []rules.FlagRule{{Key: "free-history-30d", Active: r.Active, Rollout: r.Rollout, Payload: r.Payload}}}
	}}
	return synchttp.AudioPorts{RecordingCuts: playback.RecordingCuts, CloseFastPath: captureconfig.DefaultOn(v["PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED"]), History: playbackwire.History(e.Docs, e.Clock, gate, ""), Artifacts: objects, Encode: syncstore.PlaybackJSON, Row: syncstore.PlaybackRow(e.Docs, playbackwire.Allows, nil), Dispatch: d.Dispatch, Clock: e.Clock, Demand: demand}
}
