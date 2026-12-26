package main

import (
	"crypto/sha256"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// stagingRoot holds every object staged for the owner.
var stagingRoot = fmt.Sprintf("batch-pipeline/batch_pipeline_dev/session-staging/owners/%x/", sha256.Sum256([]byte("owner")))

type holdFixture struct {
	t        *testing.T
	pool     *pgxpool.Pool
	db       docstoretest.Bench
	purger   sessionPurger
	sessions *sessionstore.Store
	mu       sync.Mutex
	onDelete func() bool
	objects  map[string]bool
}

// openHoldFixture stages one transcribed chunk whose conversation the user deleted, with
// the inferred purge that publication queues when it finds the tombstone.
func openHoldFixture(t *testing.T) *holdFixture {
	t.Helper()
	ctx := t.Context()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	sessions := sessionstore.New(pool, h.Store)
	if err = sessions.Migrate(ctx, sessionstore.HiddenSpeechFile); err != nil {
		t.Fatal(err)
	}
	privacy := sessionprivacy.New(pool)
	if err = privacy.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	f := &holdFixture{t: t, pool: pool, sessions: sessions, db: docstoretest.Open(t), objects: map[string]bool{}}
	server := httptest.NewServer(http.HandlerFunc(f.storage))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(ctx, option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	f.purger = sessionPurger{store: privacy, queue: h.Store, docs: f.db.Store, gate: eraseGate(f.db.Store), purgeMetrics: newPurgeMetrics(prometheus.NewRegistry()),
		objects: batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}}
	if _, err = f.db.Raw.Doc("users/owner/conversations/conv").Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	key := strings.Repeat("a", 64)
	f.objects[key+"/audio"] = true
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,20);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,object_generation,result)
			VALUES ('owner','` + key + `','s',1,2,'complete','gs://fixture/a',7,'{"text":"kept"}');
		UPDATE sessions SET deleted_at=clock_timestamp()`)
	return f
}

func (f *holdFixture) storage(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if r.Method == http.MethodDelete {
		if f.onDelete != nil && !f.onDelete() {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		for name := range f.objects {
			if strings.HasSuffix(r.URL.Path, name) {
				delete(f.objects, name)
			}
		}
		w.WriteHeader(http.StatusNoContent)
		return
	}
	var items []string
	prefix := r.URL.Query().Get("prefix")
	for name := range maps.Keys(f.objects) {
		chunk, _, _ := strings.Cut(name, "/")
		if prefix == stagingRoot {
			items = append(items, fmt.Sprintf(`{"name":%q,"generation":"7"}`, prefix+name))
		} else if root, ok := strings.CutSuffix(prefix, chunk+"/"); ok {
			items = append(items, fmt.Sprintf(`{"name":%q,"generation":"7"}`, root+name))
		}
	}
	w.Header().Set("Content-Type", "application/json")
	if _, err := fmt.Fprintf(w, `{"items":[%s]}`, strings.Join(items, ",")); err != nil {
		f.t.Error(err)
	}
}

func (f *holdFixture) exec(sql string) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), sql); err != nil {
		f.t.Fatal(err)
	}
}

func (f *holdFixture) hold(fields map[string]any) {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("legal_holds/owner").Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// pass makes every wait due and runs the worker's own cleanup pass.
func (f *holdFixture) pass() error {
	f.t.Helper()
	f.exec("UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE finished_at IS NULL")
	f.exec("UPDATE session_chunks SET staging_purge_at=clock_timestamp() WHERE staging_purge_at IS NOT NULL")
	return f.purger.pass(f.t.Context())
}

func (f *holdFixture) kept() (objects, transcripts int) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT count(*) FROM session_chunks WHERE result IS NOT NULL").Scan(&transcripts); err != nil {
		f.t.Fatal(err)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.objects), transcripts
}

func holdDocument(active any) map[string]any {
	return map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": active}
}

func TestPurgeWaitsForLegalHoldAndFinishesAfterRelease(t *testing.T) {
	for name, fenceFirst := range map[string]bool{"held before the purge": false, "held after the purge was fenced": true} {
		t.Run(name, func(t *testing.T) {
			f := openHoldFixture(t)
			if fenceFirst {
				f.exec("UPDATE session_privacy_purges SET fenced_at=clock_timestamp()")
			}
			f.hold(holdDocument(true))
			for range 3 {
				if err := f.pass(); err != nil {
					t.Fatal(err)
				}
			}
			if objects, transcripts := f.kept(); objects != 1 || transcripts != 1 {
				t.Fatalf("erased under an active hold: objects=%d transcripts=%d", objects, transcripts)
			}
			f.hold(holdDocument(false))
			for range 2 {
				if err := f.pass(); err != nil {
					t.Fatal(err)
				}
			}
			var finished bool
			if err := f.pool.QueryRow(t.Context(), "SELECT finished_at IS NOT NULL FROM session_privacy_purges").Scan(&finished); err != nil {
				t.Fatal(err)
			}
			if objects, transcripts := f.kept(); objects != 0 || transcripts != 0 || !finished {
				t.Fatalf("release did not finish the purge: objects=%d transcripts=%d finished=%t", objects, transcripts, finished)
			}
		})
	}
}

func TestPurgeWaitsWhenHoldAuthorityIsUnreadable(t *testing.T) {
	f := openHoldFixture(t)
	f.hold(holdDocument("yes"))
	for range 3 {
		if err := f.pass(); err == nil {
			t.Log("pass reported no failure")
		}
	}
	if objects, transcripts := f.kept(); objects != 1 || transcripts != 1 {
		t.Fatalf("erased without a readable hold state: objects=%d transcripts=%d", objects, transcripts)
	}
	f.hold(holdDocument(false))
	for range 2 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if objects, transcripts := f.kept(); objects != 0 || transcripts != 0 {
		t.Fatalf("repaired hold state did not finish the purge: objects=%d transcripts=%d", objects, transcripts)
	}
}

const eraseGatePath = "go_session_erase_gates/owner"

// eraseGateLive applies the check of hold placement in backend/database/legal_holds.py.
func (f *holdFixture) eraseGateLive() bool {
	f.t.Helper()
	snap, err := f.db.Raw.Doc(eraseGatePath).Get(f.t.Context())
	if err != nil {
		return false
	}
	left := time.Duration(0)
	if expires, ok := snap.Data()["expires_at"].(time.Time); ok {
		left = time.Until(expires)
	}
	return snap.Data()["state"] == "running" && left > 0 && left <= time.Minute
}

func TestEraseHoldsItsGateUntilItCommits(t *testing.T) {
	f := openHoldFixture(t)
	erases := 0
	f.onDelete = func() bool {
		erases++
		if !f.eraseGateLive() {
			t.Error("erased without a live gate, so a hold could land")
		}
		return true
	}
	for range 2 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if objects, transcripts := f.kept(); objects != 0 || transcripts != 0 || erases == 0 {
		t.Fatalf("purge did not finish: objects=%d transcripts=%d erases=%d", objects, transcripts, erases)
	}
	if f.db.Exists(t, eraseGatePath) {
		t.Fatal("a finished erase kept its gate")
	}
}

// A crashed worker leaves its gate behind. Until it expires the owner waits and others do not.
func TestLeftoverEraseGateDelaysOnlyItsOwner(t *testing.T) {
	f := openHoldFixture(t)
	other := strings.Repeat("b", 64)
	f.objects[other+"/audio"] = true
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('other');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,deleted_at) VALUES ('other','s','conv',1,20,now());
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,object_generation,result)
			VALUES ('other','` + other + `','s',1,2,'complete','gs://fixture/b',7,'{"text":"other"}');
		INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('other','conv')`)
	leave := func(expires time.Time) {
		if _, err := f.db.Raw.Doc(eraseGatePath).Set(t.Context(), map[string]any{"schema_version": "legal_hold_deletion_gate.v1", "uid": "owner",
			"kind": "go_session_erase", "token": "crashed", "state": "running", "started_at": expires.Add(-20 * time.Second), "expires_at": expires}); err != nil {
			t.Fatal(err)
		}
	}
	leave(time.Now().Add(20 * time.Second))
	for range 2 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if !f.objects[strings.Repeat("a", 64)+"/audio"] || f.objects[other+"/audio"] {
		t.Fatalf("remaining objects: %v", f.objects)
	}
	leave(time.Now().Add(-time.Second))
	for range 2 {
		if err := f.pass(); err != nil {
			t.Fatal(err)
		}
	}
	if objects, transcripts := f.kept(); objects != 0 || transcripts != 0 || f.db.Exists(t, eraseGatePath) {
		t.Fatalf("cleanup did not resume after the gate expired: objects=%d transcripts=%d", objects, transcripts)
	}
}

// A delete with an unknown result can still land, so the gate stays until it expires. The next try
// reads the hold again.
func TestUnknownDeleteLeavesTheGateToExpire(t *testing.T) {
	f := openHoldFixture(t)
	f.onDelete = func() bool { return false }
	for range 2 {
		if err := f.pass(); err == nil {
			t.Log("pass reported no failure")
		}
	}
	if !f.eraseGateLive() {
		t.Fatal("released the gate while a delete could still land")
	}
	f.onDelete = nil
	gate, err := f.db.Raw.Doc(eraseGatePath).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	expired := gate.Data()
	expired["expires_at"] = time.Now().Add(-time.Second)
	if _, err = gate.Ref.Set(t.Context(), expired); err != nil {
		t.Fatal(err)
	}
	f.hold(holdDocument(true))
	if err := f.pass(); err != nil {
		t.Fatal(err)
	}
	if objects, transcripts := f.kept(); objects != 1 || transcripts != 1 {
		t.Fatalf("retry ignored the new hold: objects=%d transcripts=%d", objects, transcripts)
	}
}
