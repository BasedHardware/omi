package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (tc uploadAnswer) pollSession(t *testing.T, f *uploads) {
	t.Helper()
	var update string
	switch tc.Name {
	case "pcm":
		update = "UPDATE session_chunks SET state='failed' WHERE uid=$1"
	case "split":
		update = `UPDATE session_chunks AS c
            SET state = CASE WHEN c.capture_start_s = first_start THEN 'failed' ELSE 'silent' END,
                session_id = CASE WHEN c.capture_start_s = first_start THEN c.session_id END
            FROM (SELECT min(capture_start_s) AS first_start FROM session_chunks WHERE uid=$1) first_chunk
            WHERE c.uid=$1`
	case "joined", "retry-target", "external-processing", "silence", "target":
	default:
		return
	}
	if update != "" {
		if _, err := f.b.audioPool.Exec(t.Context(), update, uploadOwner); err != nil {
			t.Fatal(err)
		}
	}
	result, ok := tc.Body.(map[string]any)
	if !ok {
		t.Fatal("missing job")
	}
	id, ok := result["job_id"].(string)
	if !ok {
		t.Fatal("missing job id")
	}
	store := sessionstore.New(f.b.audioPool, f.b.jobs)
	var status sessionstore.UploadStatus
	err := f.b.jobs.Tenant(t.Context(), uploadOwner, func(sc *queue.Scope) error {
		var err error
		status, err = store.Status(t.Context(), sc.Admitting(), id)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	wire, err := json.Marshal(status)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("session-wire %s %s", tc.Name, wire)
	tc.pollPublic(t, f, wire)
}

func (tc uploadAnswer) pollPublic(t *testing.T, f *uploads, wire []byte) {
	t.Helper()
	raw, err := os.ReadFile("testdata/syncupload/polls.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixtures map[string]struct {
		storedPoll
		Worker   any                       `json:"worker"`
		Request  map[string]string         `json:"request"`
		Activity map[string]map[string]any `json:"activity"`
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if err = d.Decode(&fixtures); err != nil {
		t.Fatal(err)
	}
	tcPoll, ok := fixtures[tc.Name]
	var current any
	if !ok || json.Unmarshal(wire, &current) != nil || !samePollJSON(t, current, tcPoll.Worker) {
		t.Fatalf("unexpected sessionstore.Status for %s: %s", tc.Name, wire)
	}
	f.b.metrics = prometheus.NewRegistry()
	u, err := f.b.statusPoll()
	if err != nil {
		t.Fatal(err)
	}
	records, err := f.b.readOnlyRecording()
	if err != nil {
		t.Fatal(err)
	}
	mux := apitest.Open(t, u, apitest.Deps{Gate: f.b, Limiter: f.b, RecordsActivity: records, ActivityHook: f.b.activityHook(ModeReadOnly, true)})
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/sync-local-files/"+tcPoll.Path, nil)
	r.Header.Set("Authorization", apitest.Bearer(uploadOwner))
	for key, value := range tcPoll.Request {
		r.Header.Set(key, value)
	}
	out := httptest.NewRecorder()
	mux.Handler().ServeHTTP(out, r)
	tcPoll.check(t, out)
	if tc.Name == "target" && len(tcPoll.Activity) != 2 {
		t.Fatal("missing mobile poll activity")
	}
	uploadAnswer{Changed: tcPoll.Activity}.activity(t, f)
	n, _, e := f.b.redis.Get(t.Context(), "rl:sync_job_poll:"+uploadOwner)
	if e != nil || n != fmt.Sprint(tcPoll.Counter) {
		t.Fatalf("poll after upload: got %q, want %d, %v", n, tcPoll.Counter, e)
	}
}
