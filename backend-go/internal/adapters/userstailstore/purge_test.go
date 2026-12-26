package userstailstore

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

type purgeReply struct {
	Status int    `json:"status"`
	Body   doc    `json:"body"`
	Media  string `json:"media"`
}

type purgeCase struct {
	Deletes [][]json.RawMessage `json:"deletes"`
	Polls   []int64             `json:"polls"`
	Objects []string            `json:"objects"`
	Name    string              `json:"name"`
	Task    json.RawMessage     `json:"task"`
	Seed    map[string]doc      `json:"seed"`
	Upload  map[string]doc      `json:"upload"`
	PG      map[string]doc      `json:"pg"`
	Peer    *purgeReply         `json:"peer"`
	Steps   []struct {
		Settle  []int64        `json:"settle_ms"`
		Notices []doc          `json:"notices"`
		Objects []string       `json:"objects"`
		Reply   purgeReply     `json:"reply"`
		Docs    map[string]doc `json:"docs"`
		PG      map[string]doc `json:"pg"`
		Reads   int            `json:"reads"`
		Yields  int            `json:"yields"`
	} `json:"steps"`
}

type purgeTasks struct {
	*providers
	runner *BatchPurger
}

func (p purgeTasks) Purge(ctx context.Context, c apix.Call, id string, generation int64, kind string) (string, error) {
	return p.runner.Purge(ctx, c, id, generation, kind)
}

func purgeHandler(t *testing.T, b docstoretest.Bench, r *BatchPurger) http.Handler {
	t.Helper()
	f := &providers{}
	s := Store{Docs: b.Store, Clock: r.Clock, Authority: f}
	u := userstail.Unit(userstail.Ports{Clock: r.Clock, Profiles: s, Privacy: s, Data: s, Storage: f, Billing: f, Tasks: purgeTasks{f, r}, Export: f, Floors: map[string]int{}})
	return apitest.Open(t, u, apitest.Deps{Gate: gate{b}, Limiter: apitest.Unlimited{}}).Handler()
}

func requestPurge(t *testing.T, h http.Handler, c purgeCase, want purgeReply) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/conversations/deletion-batch-purges/run", bytes.NewReader(c.Task))
	if c.Name != "noauth" {
		req.Header.Set("Authorization", "Bearer "+apitest.TestOIDCIdentity)
	}
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	got := purgeReply{Status: w.Code, Media: w.Header().Get("Content-Type")}
	if err := json.Unmarshal(w.Body.Bytes(), &got.Body); err != nil {
		t.Fatalf("%d %s: %v", w.Code, w.Body, err)
	}
	comparePurge(t, "reply", got, want)
}

func comparePurge(t *testing.T, label string, got, want any) {
	t.Helper()
	a, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(a, b) {
		t.Errorf("%s Go %s Python %s", label, a, b)
	}
}

func seedPurge(t *testing.T, b docstoretest.Bench, docs map[string]doc) {
	t.Helper()

	for key, row := range docs {
		seedTypes(row)
		if _, err := b.Raw.Doc(key).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
}

func purgeDump(t *testing.T, b docstoretest.Bench) map[string]doc {
	t.Helper()
	base := "http://" + os.Getenv(docstoretest.HostEnv) + "/v1/" + strings.TrimSuffix(b.Raw.Doc("x/y").Path, "/x/y")
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, base+":runQuery", strings.NewReader(`{"structuredQuery":{"from":[{"allDescendants":true}]}}`))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := (&http.Client{Timeout: 10 * time.Second}).Do(req)
	if err != nil {
		t.Fatal(err)
	}
	payload, err := io.ReadAll(resp.Body)
	if closeErr := resp.Body.Close(); closeErr != nil {
		t.Fatal(closeErr)
	}
	if err != nil || resp.StatusCode != http.StatusOK {
		t.Fatalf("%v %s", err, payload)
	}
	var rows []struct {
		Document struct {
			Name string `json:"name"`
		} `json:"document"`
	}
	if err = json.Unmarshal(payload, &rows); err != nil {
		t.Fatal(err)
	}
	out := map[string]doc{}
	for _, row := range rows {
		_, key, ok := strings.Cut(row.Document.Name, "/documents/")
		if !ok {
			continue
		}
		snap, e := b.Raw.Doc(key).Get(t.Context())
		if e != nil {
			t.Fatal(e)
		}
		d := snap.Data()
		if strings.HasPrefix(key, "legal_hold_deletion_gates/") && d["token"] != "<token>" {
			maskPurgeID(t, d, "token")
		}
		if strings.Count(key, "/") == 1 && strings.HasPrefix(key, "batch_pipeline_privacy/") && d["memo_token"] != "<memo_token>" {
			maskPurgeID(t, d, "memo_token")
		}
		out[key] = d
	}
	if scan := field[doc](out[batchJobs+"/task"], "owner_scan"); scan != nil {
		for k, key := range map[string]string{"token": "run_token", "epoch": "scan_epoch"} {
			for id := range field[doc](scan, "members") {
				d := out[batchJobs+"/"+id]
				if d[key] != scan[k] {
					t.Fatal("scan mismatch", key)
				}
				d[key] = "<" + k + ">"
			}
			maskPurgeID(t, scan, k)
		}
	}
	return out
}

func maskPurgeID(t *testing.T, d doc, key string) {
	t.Helper()
	v, err := hex.DecodeString(field[string](d, key))
	if err != nil || len(v) != 16 {
		t.Fatalf("bad %s", key)
	}
	d[key] = "<" + key + ">"
}

func execShadow(t *testing.T, pool *pgxpool.Pool, sql string, args ...any) {
	t.Helper()
	if _, err := pool.Exec(t.Context(), sql, args...); err != nil {
		t.Fatal(err)
	}
}

func openShadow(t *testing.T, c purgeCase) *pgxpool.Pool {
	t.Helper()
	pool, err := pgxpool.New(t.Context(), pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	schema, err := os.ReadFile("../../../../backend/database/jobstore/migrations/0001_doc_mode_store.sql")
	if err != nil {
		t.Fatal(err)
	}
	execShadow(t, pool, string(schema))
	for key, row := range c.PG {
		parts := strings.Split(key, "/")
		switch parts[1] {
		case "jobs":
			execShadow(t, pool, "INSERT INTO jobs (namespace,key,doc) VALUES ($1,$2,$3)", parts[0], parts[2], row)
		case "control":
			execShadow(t, pool, "INSERT INTO control (namespace,key,doc) VALUES ($1,$2,$3)", parts[0], parts[2], row)
		case "results":
			execShadow(t, pool, "INSERT INTO results (namespace,key,doc) VALUES ($1,$2,$3)", parts[0], parts[2], row)
		default:
			execShadow(t, pool, "INSERT INTO docs (namespace,tbl,key,doc) VALUES ($1,$2,$3,$4)", parts[0], parts[1], parts[2], row)
		}
	}
	if c.Name == "interrupt" {
		execShadow(t, pool, `CREATE FUNCTION fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'interrupted'; END $$;
  CREATE TRIGGER stop BEFORE DELETE ON docs FOR EACH ROW WHEN (OLD.key='a') EXECUTE FUNCTION fail()`)
	}
	return pool
}

func shadowDump(t *testing.T, pool *pgxpool.Pool) map[string]doc {
	t.Helper()
	rows, err := pool.Query(t.Context(), `SELECT namespace,tbl,key,doc FROM docs UNION ALL SELECT namespace,'jobs',key,doc FROM jobs
 UNION ALL SELECT namespace,'results',key,doc FROM results UNION ALL SELECT namespace,'control',key,doc FROM control`)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	out := map[string]doc{}
	for rows.Next() {
		var ns, table, id string
		var row doc
		if err = rows.Scan(&ns, &table, &id, &row); err != nil {
			t.Fatal(err)
		}
		out[ns+"/"+table+"/"+id] = row
	}
	if err = rows.Err(); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestPurgeParity(t *testing.T) {
	raw, err := os.ReadFile("../../../parity/port_goldens/deletion.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []purgeCase
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) { replayPurge(t, c) })
	}
}

type measuredClock struct {
	clock.Fixed
	spent  bool
	yields int
	poll   func(time.Duration)
	settle func(time.Duration)
}

func (c *measuredClock) Now() time.Time {
	if c.spent {
		c.spent = false
		return c.T.Add(-20 * time.Minute)
	}
	return c.T
}

func (c *measuredClock) After(d time.Duration) <-chan time.Time {
	switch {
	case d == 2*time.Second:
		c.settle(d)
	case d == 600*time.Millisecond:
		c.yields++
	case d <= 500*time.Millisecond:
		c.poll(d)
	}
	return c.Fixed.After(d)
}

func deletionBench(t *testing.T, reads *atomic.Int64) docstoretest.Bench {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) {},
	})
	t.Setenv(docstoretest.HostEnv, host)
	return b
}

func purgeFixture(t *testing.T, c purgeCase, reads *atomic.Int64) (docstoretest.Bench, *BatchPurger) {
	t.Helper()
	b := deletionBench(t, reads)
	seedPurge(t, b, c.Seed)
	r := &BatchPurger{Docs: b.Store, Shadow: openShadow(t, c), Clock: clock.Fixed{T: time.Date(2024, 1, 1, 0, 0, 0, 0, time.UTC)},
		Token:  func() string { return hex.EncodeToString([]byte(rand.Text()[:16])) },
		Notify: func(context.Context, string, string) error { return nil }}
	return b, r
}

func replayPurge(t *testing.T, c purgeCase) {
	t.Helper()
	var reads atomic.Int64
	b, r := purgeFixture(t, c, &reads)
	timer := &measuredClock{}
	timer.T = r.Clock.Now()
	var waits []int64
	timer.settle = func(d time.Duration) {
		waits = append(waits, d.Milliseconds())
		if strings.HasPrefix(c.Name, "mirror_late") && len(waits) == 2 {
			owner := sha256.Sum256([]byte("uid-test-purge"))
			execShadow(t, r.Shadow, `INSERT INTO results (namespace,key,doc) VALUES
            ('batch_pipeline_dev','late',jsonb_build_object('owner_key',$1::text,'state','old')),
            ('batch_pipeline_dev','preserve','{"owner_key":"other","state":"old"}')`, hex.EncodeToString(owner[:]))
		}
	}
	var polls []int64
	timer.poll = func(d time.Duration) {
		if strings.HasPrefix(c.Name, "versions_") {
			return
		}
		if d < 100*time.Millisecond {
			d = 50 * time.Millisecond
		}
		polls = append(polls, d.Milliseconds())
		if c.Name == "gate_release" && len(polls) == 2 {
			key := "legal_hold_deletion_gates/uid-test-purge"
			gate := c.Seed[key]
			gate["state"] = "completed"
			seedPurge(t, b, map[string]doc{key: gate})
		}
	}
	r.Clock = timer
	root := audioDirectory(t, c, r)
	h := purgeHandler(t, b, r)
	checkNotices := localNotices(t, c, r)
	once := false
	localArchive(t, c, root, r, b, func() {
		if !once {
			once = true
			if c.Name == "rearm" || c.Name == "sealed_rearm" {
				ref := b.Raw.Doc(batchJobs + "/task")
				snap, err := ref.Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				row := snap.Data()
				row["arm_revision"] = c.Upload[batchJobs+"/task"]["arm_revision"]
				if _, err = ref.Set(t.Context(), row); err != nil {
					t.Fatal(err)
				}
			} else {
				seedPurge(t, b, c.Upload)
			}
			if c.Peer != nil {
				requestPurge(t, h, c, *c.Peer)
			}
		}
	})
	for i, step := range c.Steps {
		if i > 0 && c.Name == "interrupt" {
			execShadow(t, r.Shadow, "DROP TRIGGER stop ON docs")
		}
		if i > 0 && (c.Name == "upload" || c.Name == "sealed_upload" || c.Name == "later_upload") {
			timer.T = timer.T.Add(4 * time.Minute)
		}
		timer.yields = 0
		waits = []int64{}
		timer.spent = i == 0 && strings.HasPrefix(c.Name, "budget_")
		reads.Store(0)
		requestPurge(t, h, c, step.Reply)
		checkNotices(step.Notices)
		comparePurge(t, "shadow waits", waits, step.Settle)
		comparePurge(t, "polls", polls, c.Polls)
		if timer.yields != step.Yields {
			t.Errorf("yields Go %d Python %d", timer.yields, step.Yields)
		}
		t.Logf("Firestore reads Python %d Go %d", step.Reads, reads.Load())
		if c.Peer != nil && !once {
			t.Fatal("no overlapping request")
		}
		comparePurge(t, "chunks", audioFiles(t, root), step.Objects)
		comparePurge(t, "Firestore", purgeDump(t, b), step.Docs)
		comparePurge(t, "Postgres", shadowDump(t, r.Shadow), step.PG)
	}
}

func TestPurgeAccountFence(t *testing.T) {
	c := purgeCase{Seed: map[string]doc{batchJobs + "/task": {"uid": owner, "conversation_id": "c", "generation": 1}}, Task: json.RawMessage(`{"job_id":"task","generation":1}`)}
	var reads atomic.Int64
	b, r := purgeFixture(t, c, &reads)
	b.Mark(t, owner, doc{"wipe_status": "running"})
	before := purgeDump(t, b)
	requestPurge(t, purgeHandler(t, b, r), c, purgeReply{500, doc{"status": "retry"}, "application/json"})
	comparePurge(t, "fenced", purgeDump(t, b), before)
}

func seedTypes(d doc) {
	for key, v := range d {
		switch x := v.(type) {
		case string:
			if ts, err := time.Parse(time.RFC3339Nano, x); err == nil {
				d[key] = ts
			}
		case float64:
			if float64(int64(x)) == x {
				d[key] = int64(x)
			}
		case doc:
			seedTypes(x)
		}
	}
}

func audioDirectory(t *testing.T, c purgeCase, r *BatchPurger) string {
	t.Helper()
	root := t.TempDir()
	for _, name := range c.Objects {
		p := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(p), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte("fixture"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	r.DeleteChunks = func(ctx context.Context, prefix string) error {
		for _, name := range audioFiles(t, root) {
			if strings.HasPrefix(name, prefix) {
				if err := os.Remove(filepath.Join(root, name)); err != nil {
					return err
				}
			}
		}
		return ctx.Err()
	}
	return root
}

func audioFiles(t *testing.T, root string) []string {
	t.Helper()
	files := []string{}
	err := fs.WalkDir(os.DirFS(root), ".", func(name string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if !entry.IsDir() {
			files = append(files, name)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return files
}
