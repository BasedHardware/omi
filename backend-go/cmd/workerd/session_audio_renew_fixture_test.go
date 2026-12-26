package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const day = 24 * time.Hour

// renewedBucket keeps every version it was ever given, so a deletion that misses one is seen.
type renewedBucket struct {
	mu       sync.Mutex
	versions map[string][]*gcs.Object
	now      func() time.Time
	// during runs inside a rewrite, before the new version exists.
	during   func()
	rewrites int
}

func (b *renewedBucket) put(name string, written time.Time) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.versions[name] = append(b.versions[name], &gcs.Object{Name: name, Generation: written.UnixMicro(), ContentType: "application/octet-stream", StorageClass: "STANDARD"})
}

func (b *renewedBucket) left() int {
	b.mu.Lock()
	defer b.mu.Unlock()
	n := 0
	for _, versions := range b.versions {
		n += len(versions)
	}
	return n
}

func (b *renewedBucket) current(name string) *gcs.Object {
	b.mu.Lock()
	defer b.mu.Unlock()
	if versions := b.versions[name]; len(versions) > 0 {
		return versions[len(versions)-1]
	}
	return nil
}

func (b *renewedBucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	_, name, one := strings.Cut(r.URL.Path, "/o/")
	w.Header().Set("Content-Type", "application/json")
	switch {
	case r.Method == http.MethodPost:
		name, _, _ = strings.Cut(name, "/rewriteTo/")
		b.rewrite(w, r, name)
	case !one:
		b.mu.Lock()
		defer b.mu.Unlock()
		var items []*gcs.Object
		for object, versions := range b.versions {
			if strings.HasPrefix(object, r.URL.Query().Get("prefix")) {
				items = append(items, versions...)
			}
		}
		reply(w, &gcs.Objects{Items: items})
	case r.Method == http.MethodDelete:
		b.mu.Lock()
		defer b.mu.Unlock()
		generation, err := strconv.ParseInt(r.URL.Query().Get("generation"), 10, 64)
		if err != nil {
			panic(err)
		}
		if b.versions[name] = slices.DeleteFunc(b.versions[name], func(o *gcs.Object) bool { return o.Generation == generation }); len(b.versions[name]) == 0 {
			delete(b.versions, name)
		}
		w.WriteHeader(http.StatusNoContent)
	default:
		if object := b.current(name); object != nil {
			reply(w, object)
			return
		}
		http.NotFound(w, r)
	}
}

func (b *renewedBucket) rewrite(w http.ResponseWriter, r *http.Request, name string) {
	if b.during != nil {
		b.during()
	}
	old := b.current(name)
	if old == nil || r.URL.Query().Get("ifGenerationMatch") != strconv.FormatInt(old.Generation, 10) {
		http.Error(w, "generation", http.StatusPreconditionFailed)
		return
	}
	var body gcs.Object
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		panic(err)
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	b.rewrites++
	body.Name, body.Generation = name, b.now().UnixMicro()+int64(b.rewrites)
	b.versions[name] = append(b.versions[name], &body)
	reply(w, &gcs.RewriteResponse{Done: true, Resource: &body})
}

func reply(w http.ResponseWriter, body any) {
	if err := json.NewEncoder(w).Encode(body); err != nil {
		panic(err)
	}
}

const renewalKey = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"

// renewalList seals a list for the given accounts.
func renewalList(madeAt time.Time, uids ...string) []byte {
	key, err := hex.DecodeString(renewalKey)
	if err != nil {
		panic(err)
	}
	seal := func(text string) []byte {
		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(text))
		return mac.Sum(nil)
	}
	entries := make([]string, len(uids))
	for i, uid := range uids {
		entries[i] = base64.RawURLEncoding.EncodeToString(seal("renewal-exclusion-v1:" + uid)[:16])
	}
	slices.Sort(entries)
	text := fmt.Sprintf(`{"version":1,"made_at":%q,"entries":%d}`, madeAt.UTC().Format(time.RFC3339), len(uids)) + "\n" + strings.Join(entries, "\n") + "\n"
	return []byte(text + hex.EncodeToString(seal(text)) + "\n")
}

type renewalFixture struct {
	sessionAudioFixture
	bucket  *renewedBucket
	objects batchobjects.SessionObjects
	privacy sessionprivacy.Store
	secrets map[string][]byte
	failing error
	renewal *audioRenewal
}

func newRenewalFixture(t *testing.T) *renewalFixture {
	t.Helper()
	f := &renewalFixture{sessionAudioFixture: newSessionAudioFixture(t)}
	f.bucket = &renewedBucket{versions: map[string][]*gcs.Object{}, now: func() time.Time { return f.now }}
	server := httptest.NewServer(f.bucket)
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	f.objects = batchobjects.SessionObjects{Objects: client.Objects, Bucket: "bucket", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
	f.privacy = sessionprivacy.New(f.pool)
	f.at(f.now)
	return f
}

// at starts the worker anew at the given time, with a fresh list it has not read yet.
func (f *renewalFixture) at(now time.Time) {
	f.now = now
	f.secrets = map[string][]byte{"list": renewalList(now, "somebody-else"), "key": []byte(renewalKey + "\n")}
	f.renewal = &audioRenewal{cfg: audioRenewalConfig{List: "list", Key: "key", LeastEntries: 1, DailyFiles: 100}, store: f.s, queue: f.q,
		admit: f.privacy.AdmitPrepared, objects: f.objects, leads: func(context.Context) bool { return true },
		secret: func(_ context.Context, name string) ([]byte, error) { return f.secrets[name], f.failing },
		clock:  clock.Fixed{T: now}, audioRenewalMetrics: newAudioRenewalMetrics(prometheus.NewRegistry())}
}

// waits stores one recording of n pieces whose save says that it waits. Its sound arrived and its copies were
// written so long ago.
func (f *renewalFixture) waits(uid, id string, n int, received, copied time.Duration) {
	f.t.Helper()
	f.seed(uid, id, "conv-"+id, n)
	f.exec(`UPDATE session_chunks SET received_at=$3,object_uri='gs://bucket/batch-pipeline/batch_pipeline_dev/session-staging/owners/'
		||encode(sha256(convert_to($1,'UTF8')),'hex')||'/'||chunk_key||'/audio',object_generation=$4 WHERE uid=$1 AND session_id=$2`,
		uid, id, f.now.Add(-received), f.now.Add(-copied).UnixMicro())
	for _, name := range f.names(id) {
		f.bucket.put(name, f.now.Add(-copied))
	}
	f.exec("UPDATE sessions SET audio_retry_at=$2 WHERE session_id=$1", id, f.now.Add(time.Hour))
	if code, _ := f.call(uid, sessionAudioSavedPath, `{"session":"`+id+`","pieces":{},"finished":false,"waiting":"unplaced"}`); code != http.StatusOK {
		f.t.Fatalf("the save could not say why it waits: %d", code)
	}
}

func (f *renewalFixture) names(id string) []string {
	f.t.Helper()
	var names []string
	if err := f.pool.QueryRow(f.t.Context(), `SELECT COALESCE(array_agg(replace(object_uri,'gs://bucket/','') ORDER BY chunk_key),'{}')
		FROM session_chunks WHERE session_id=$1 AND object_uri IS NOT NULL`, id).Scan(&names); err != nil {
		f.t.Fatal(err)
	}
	return names
}

func (f *renewalFixture) recorded() int64 {
	f.t.Helper()
	var generation int64
	if err := f.pool.QueryRow(f.t.Context(), "SELECT max(object_generation) FROM session_chunks").Scan(&generation); err != nil {
		f.t.Fatal(err)
	}
	return generation
}

// run makes one pass and returns what it counted.
func (f *renewalFixture) run() string {
	f.t.Helper()
	err := f.renewal.pass(f.t.Context())
	var said []string
	for _, outcome := range []string{"renewed", "adopted", "excluded", "held", "gone", "refused", "settled", "error"} {
		if n := metricValue(f.t, f.renewal.files.WithLabelValues(outcome)); n > 0 {
			said = append(said, fmt.Sprintf("%s %.0f", outcome, n))
		}
	}
	for _, outcome := range []string{"ok", "list", "limit", "error"} {
		if metricValue(f.t, f.renewal.passes.WithLabelValues(outcome)) > 0 {
			said = append(said, outcome)
		}
	}
	if err != nil {
		said = append(said, "failed")
	}
	return strings.Join(said, ", ")
}

func (f *renewalFixture) purge() {
	f.t.Helper()
	purger := sessionPurger{store: f.privacy, objects: f.objects, gate: noHold, purgeMetrics: newPurgeMetrics(prometheus.NewRegistry())}
	if err := purger.pass(f.t.Context()); err != nil {
		f.t.Error(err)
	}
}
