package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type recorder struct{ jobs []synchttp.Task }

func (r *recorder) Merge(_ context.Context, _ apix.Call, t synchttp.Task) (int, synchttp.Outcome) {
	r.jobs = append(r.jobs, t)
	return 409, synchttp.Outcome{State: "locked"}
}

func TestSelectedInternalListener(t *testing.T) {
	const path = "/v2/audio-merge-jobs/run"
	env := map[string]string{"AUDIO_MERGE_HANDLER_URL": "https://worker.example" + path,
		"GOOGLE_CLOUD_PROJECT": "demo", "REDIS_DB_HOST": "localhost", "SYNC_TASKS_PROJECT": "demo", "SYNC_TASKS_LOCATION": "test", "AUDIO_MERGE_TASKS_QUEUE": "test", "SYNC_TASKS_INVOKER_SA": "tasks@example.invalid", "BUCKET_PRIVATE_CLOUD_SYNC": "private", "ENCRYPTION_SECRET": "test", "OMI_ENV_STAGE": "dev"}
	get := func(key string) string { return env[key] }
	if _, err := playbackwire.ReadMergeConfig(get); err == nil {
		t.Fatal("default mount")
	}
	env["AUDIO_MERGE_WORKER_ENABLED"] = "true"
	cfg, err := playbackwire.ReadMergeConfig(get)
	if err != nil {
		t.Fatal(err)
	}
	if !cfg.ListRegional {
		t.Fatal("regional listing must default on")
	}
	for value, on := range map[string]bool{"false": false, "OFF": false, "0": false, "no": false, "true": true, "typo": true} {
		env["RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED"] = value
		if switched, e := playbackwire.ReadMergeConfig(get); e != nil || switched.ListRegional != on {
			t.Fatalf("switch %q: %t, %v", value, switched.ListRegional, e)
		}
	}
	spy := &recorder{}
	s, err := listener(cfg, spy, prometheus.NewRegistry(), func(_ context.Context, token, aud string) (*idtoken.Payload, error) {
		if aud != env["AUDIO_MERGE_HANDLER_URL"] {
			t.Error("wrong audience")
		}
		return &idtoken.Payload{Claims: map[string]any{"email": token, "email_verified": true}}, nil
	})
	if err != nil {
		t.Fatal(err)
	}
	const file = `{"schema_version":1,"uid":"u","conversation_id":"c","audio_file_id":"f","timestamps":[10]}`
	const conversation = `{"schema_version":2,"uid":"u","conversation_id":"c"}`
	for _, tc := range []struct {
		route, token, body string
		code               int
	}{
		{path, "wrong", file, 403}, {path, cfg.Tasks.ServiceAccount, file, 409}, {path, cfg.Tasks.ServiceAccount, conversation, 409}, {"/v1/sync/audio/urls", cfg.Tasks.ServiceAccount, file, 404},
	} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, tc.route, strings.NewReader(tc.body))
		req.Header.Set("Authorization", "Bearer "+tc.token)
		req.Header.Set("X-CloudTasks-TaskRetryCount", "2")
		w := httptest.NewRecorder()
		s.Handler().ServeHTTP(w, req)
		if w.Code != tc.code {
			t.Fatalf("%s: got %d want %d", tc.route, w.Code, tc.code)
		}
	}
	if len(spy.jobs) != 2 || spy.jobs[0].FileID != "f" || spy.jobs[1].Retry != 2 {
		t.Fatal(spy.jobs)
	}
	env["AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED"] = "true"
	env["BUCKET_AUDIO_CANONICAL_REGIONAL"] = "private"
	if _, err = playbackwire.ReadMergeConfig(get); err == nil {
		t.Fatal("aliased regional bucket")
	}
}

func TestLegacyWriteFence(t *testing.T) {
	for _, tc := range []struct {
		state      string
		generation int64
		deny       bool
	}{
		{"legacy", 0, false}, {"rolled_back_stranded", 0, false}, {"legacy", 1, true}, {"rolled_back_stranded", 2, true},
		{"migrated", 0, true}, {"migrating", 0, true}, {"new", 0, true}, {"unknown", 0, true}, {"legacy", -1, true},
	} {
		row := map[string]any{"uid": "u", "state": tc.state, "account_generation": tc.generation}
		if blocked("u", row) != tc.deny || !blocked("another", row) {
			t.Fatal(tc)
		}
	}
}

func TestRedisTLSFollowsPythonEnv(t *testing.T) {
	env := map[string]string{"AUDIO_MERGE_WORKER_ENABLED": "true", "AUDIO_MERGE_HANDLER_URL": "https://worker.example/v2/audio-merge-jobs/run",
		"GOOGLE_CLOUD_PROJECT": "demo", "REDIS_DB_HOST": "localhost", "SYNC_TASKS_PROJECT": "demo", "SYNC_TASKS_LOCATION": "test", "AUDIO_MERGE_TASKS_QUEUE": "test", "SYNC_TASKS_INVOKER_SA": "tasks@example.invalid", "BUCKET_PRIVATE_CLOUD_SYNC": "private", "ENCRYPTION_SECRET": "test", "OMI_ENV_STAGE": "dev"}
	get := func(key string) string { return env[key] }
	cfg, err := playbackwire.ReadMergeConfig(get)
	if err != nil || cfg.Redis.TLS || cfg.Redis.TLSCA != "" {
		t.Fatalf("default redis = %+v, %v", cfg.Redis, err)
	}
	env["REDIS_DB_TLS"], env["REDIS_DB_TLS_CA_CERT"] = "yes", "/etc/redis/ca.pem"
	cfg, err = playbackwire.ReadMergeConfig(get)
	if err != nil || !cfg.Redis.TLS || cfg.Redis.TLSCA != "/etc/redis/ca.pem" || cfg.Redis.Addr != "localhost:6379" {
		t.Fatalf("TLS redis = %+v, %v", cfg.Redis, err)
	}
	env["REDIS_DB_TLS"] = "enable"
	if _, err = playbackwire.ReadMergeConfig(get); err == nil || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
		t.Fatalf("unknown REDIS_DB_TLS: %v", err)
	}
}
