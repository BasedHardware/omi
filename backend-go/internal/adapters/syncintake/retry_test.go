package syncintake

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type retryGate struct{ docs *docstore.Store }

func (g retryGate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	m, err := g.docs.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: m != nil, Status: m["wipe_status"]}, err
}

type probeCase struct {
	Name    string            `json:"name"`
	Wait    string            `json:"wait"`
	Grant   string            `json:"grant"`
	Payload json.RawMessage   `json:"payload"`
	Headers map[string]string `json:"headers"`
	Status  int               `json:"status"`
	Body    any               `json:"body"`
}

func TestRetryFastAPI(t *testing.T) {
	db := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	var fixtures struct {
		Cases       []probeCase `json:"cases"`
		RecoveryKey string      `json:"recovery_key"`
	}
	raw, err := os.ReadFile("testdata/retry.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &fixtures); err != nil {
		t.Fatal(err)
	}
	env := map[string]string{"SYNC_RECORD_COVERAGE_PRECHECK_PERCENT": "100", "SYNC_RECORD_COVERAGE_RECOVERY_PERCENT": "100", "RECORD_WAL_HANDOFF_ENABLED": "false"}
	lookup := func(name string) (string, bool) { v, ok := env[name]; return v, ok }
	store := &Store{Docs: db.Store, Waits: NewWaitPolicy(redis, lookup)}
	clk := clock.Fixed{T: time.Unix(1800000000, 250000000)}
	ports := api.Ports{Store: api.Fenced[*docstore.Tx]{}, Cache: api.RedisCache{}, Clock: clk, Secret: []byte("synthetic-test-key")}
	unit, err := api.UploadUnit(ports, store, []string{"X-Test-BYOK"})
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range unit.Routes {
		if r.Method == http.MethodPut {
			unit.Routes = []apix.Route{r}
			break
		}
	}
	h := apitest.Open(t, unit, apitest.Deps{Gate: retryGate{db.Store}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}).Handler()
	send := func(tc probeCase, uid string) *httptest.ResponseRecorder {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPut, "/v2/sync-local-files", bytes.NewReader(tc.Payload))
		if uid != "" {
			r.Header.Set("Authorization", apitest.Bearer(uid))
		}
		r.Header.Set("Content-Type", "application/json")
		for k, v := range tc.Headers {
			r.Header.Set(k, v)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w
	}
	set := func(key, value string) {
		t.Helper()
		if e := redis.SetEX(t.Context(), key, value, time.Minute); e != nil {
			t.Fatal(e)
		}
	}
	conversation := "cache:" + base64.StdEncoding.EncodeToString([]byte("sync:record_wait:v1:owner:target"))
	set(conversation, `{"reason":"reservation_pending"}`)
	set("sync:record_coverage_wait:v2:"+strings.Repeat("b", 64), "1")
	set(fixtures.RecoveryKey, "1799900000")
	cases := map[string]probeCase{}
	for _, tc := range fixtures.Cases {
		cases[tc.Name] = tc
		w := send(tc, "owner")
		var body any
		if w.Body.Len() > 0 {
			if err = json.Unmarshal(w.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
		}
		got, marshalErr := json.Marshal(body)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		want, marshalErr := json.Marshal(tc.Body)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		if w.Code != tc.Status || !bytes.Equal(got, want) || w.Header().Get("X-Omi-Wal-Coverage") != tc.Wait ||
			w.Header().Get("X-Omi-Wal-Coverage-Recovery") != tc.Grant || (w.Header().Get("Retry-After") != "") != (tc.Status == http.StatusServiceUnavailable) {
			t.Errorf("%s: %d %v %s", tc.Name, w.Code, w.Header(), w.Body)
		}
	}
	check := func(name, uid string, code int) {
		t.Helper()
		if w := send(cases[name], uid); w.Code != code {
			t.Fatalf("%s: %d %s", name, w.Code, w.Body)
		}
	}
	check("coverage", "", 401)
	check("coverage", "another-owner", 204)
	set(conversation, `{"reason":"record_jobs_missing"}`)
	check("conversation", "owner", 204)
	set(conversation, `{"reason":"audio_coverage_unproven"}`)
	check("conversation", "owner", 204)
	set(conversation, `{"reason":"reservation_pending"}`)
	check("conversation", "owner", 503)
	if _, err = db.Raw.Doc("users/owner/conversations/target").Set(t.Context(), row{"record_wal_handoff_present": true}); err != nil {
		t.Fatal(err)
	}
	check("conversation", "owner", 204)
	env["SYNC_RECORD_COVERAGE_WAIT_MEMO"] = "off"
	store.Waits = NewWaitPolicy(redis, lookup)
	check("coverage", "owner", 204)
	env["SYNC_RECORD_COVERAGE_WAIT_MEMO"] = "on"
	env["RECORD_WAL_PACKET_DIFF_MODE"] = "enforce"
	env["RECORD_WAL_PACKET_DIFF_PERCENT"] = "100"
	store.Waits = NewWaitPolicy(redis, lookup)
	check("coverage", "owner", 204)
	store.Waits = NewWaitPolicy(redis, func(string) (string, bool) { return "", false })
	check("conversation", "owner", 204)
	db.Mark(t, "owner", row{"wipe_status": "pending_deletion"})
	check("coverage", "owner", 403)
	// Simulate deletion between auth and the handoff read. The stale gate
	// must not turn a refused transaction into an ordinary 204.
	store.Waits = NewWaitPolicy(redis, lookup)
	h = apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}).Handler()
	check("conversation", "owner", 503)
}

func TestWaitPolicy(t *testing.T) {
	env := map[string]string{}
	policy := func() WaitPolicy {
		return NewWaitPolicy(nil, func(k string) (string, bool) { v, ok := env[k]; return v, ok })
	}
	if w := policy(); w.conversation || w.precheck != 0 || w.recovery != 0 || w.seconds != 1800 {
		t.Fatal(w)
	}
	env["SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS"] = "1"
	env["SYNC_RECORD_COVERAGE_PRECHECK_PERCENT"] = "100.1"
	if w := policy(); w.seconds != 30 || inWaitCohort("owner", "sync-record-coverage-precheck", w.precheck) {
		t.Fatal(w)
	}
}
