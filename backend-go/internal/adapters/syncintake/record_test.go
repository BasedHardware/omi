package syncintake

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"maps"
	"math"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const recordOwner = "record-owner"
const recordTarget = "users/record-owner/conversations/target"
const recordDevice = "android_abcdef01"

type postOracle struct {
	Cases map[string]struct {
		Status  int               `json:"status"`
		Body    string            `json:"body"`
		Headers map[string]string `json:"headers"`
	} `json:"cases"`
	Key     string `json:"key"`
	Content string `json:"content"`
	Record  string `json:"record"`
	Segment string `json:"segment"`
	URI     string `json:"uri"`
	Name    string `json:"name"`
	Raw     []byte `json:"raw"`
	Sealed  []byte `json:"sealed"`
	Bundle  string `json:"bundle"`
	File    string `json:"file"`
}

type postBench struct {
	postOracle
	db          docstoretest.Bench
	store       *Store
	handler     http.Handler
	logs        []string
	target, job row
	reads       atomic.Int32
	change      atomic.Bool
}

func (f *postBench) put(t *testing.T, path string, data row) {
	t.Helper()
	if _, err := f.db.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func openRecord(t *testing.T) *postBench {
	t.Helper()
	f := &postBench{db: docstoretest.Open(t)}
	data, err := os.ReadFile("testdata/post.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &f.postOracle); err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.reads.Add(1)
		if f.change.Load() {
			if _, e := f.db.Raw.Doc("batch_pipeline_privacy/"+sha(recordOwner)).Set(r.Context(), row{"generation": 4}); e != nil {
				t.Error(e)
			}
		}
		if r.URL.Query().Get("generation") != "7" || r.URL.Query().Get("ifGenerationMatch") != "7" {
			t.Error("unpinned read")
		}
		if _, e := w.Write(f.Sealed); e != nil {
			t.Error(e)
		}
	}))
	t.Cleanup(srv.Close)
	client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/"))
	if err != nil {
		t.Fatal(err)
	}
	clk := clock.Fixed{T: time.Unix(1800000100, 0)}
	f.store = &Store{Docs: f.db.Store, Enabled: true, Stage: "prod", Clock: clk, Waits: NewWaitPolicy(redistest.Open(t, os.Getenv), func(string) (string, bool) { return "", false }),
		Artifacts: RecordArtifacts{Objects: client.Objects, Bucket: "fixture", Codec: crypt.New("omi_test_secret_0123456789abcdef0123")}}
	ports := api.Ports{RecordLog: func(line string) { f.logs = append(f.logs, line) }, Store: api.Fenced[*docstore.Tx]{}, Cache: api.RedisCache{}, Clock: clk, Secret: []byte("synthetic-test-key")}
	u, err := api.UploadUnit(ports, f.store, []string{"X-Test-BYOK"})
	if err != nil {
		t.Fatal(err)
	}
	f.handler = apitest.Open(t, u, apitest.Deps{Gate: retryGate{f.db.Store}, Limiter: apitest.Unlimited{}, ActivityHook: func(context.Context, apix.Activity) {}}).Handler()
	f.target = row{"source": "omi", "client_device_id": recordDevice, "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true, "record_audio_closed": true}
	f.put(t, "users/"+recordOwner, row{"private_cloud_sync_enabled": true})
	f.put(t, recordTarget, f.target)
	f.put(t, "batch_pipeline_privacy/"+sha(recordOwner), row{"generation": 3})
	f.job = row{"segment_id": f.Segment, "owner_id": recordOwner, "capture_at": 1800000000.0, "duration_seconds": 0.00025, "audio_uri": f.URI, "priority": 1, "conversation_id": "target", "privacy_generation": 3, "state": "committed"}
	return f
}

func (f *postBench) seedJobs(t *testing.T) {
	t.Helper()
	f.put(t, intakes+"/bp_"+f.Record, row{"owner_id": recordOwner, "conversation_id": "target", "content_id": f.Record, "segment_ids": []string{f.Segment}, "total_files": 1, "lane": "fresh"})
	f.put(t, "batch_pipeline_prod_jobs/"+f.Segment, f.job)
	f.put(t, "users/"+recordOwner+"/sync_content_ledger/"+f.Record, row{"dispatch_protocol": "batch_v1", "job_id": "bp_" + f.Record, "status": "completed", "result": row{"total_segments": 1, "failed_segments": 0, "errors": []string{}, "outcome": "success"}})
}

func (f *postBench) send(t *testing.T, raw []byte) *httptest.ResponseRecorder {
	t.Helper()
	f.logs = nil
	var body bytes.Buffer
	w := multipart.NewWriter(&body)
	part, err := w.CreateFormFile("files", f.Name)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = part.Write(raw); err != nil {
		t.Fatal(err)
	}
	if err = w.Close(); err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files?conversation_id=target", &body)
	r.Header.Set("Authorization", apitest.Bearer(recordOwner))
	r.Header.Set("Content-Type", w.FormDataContentType())
	r.Header.Set("X-App-Platform", "Android")
	r.Header.Set("X-Device-Id-Hash", "ABCDEF01")
	r.Header.Set("X-Cloud-Trace-Context", strings.Repeat("A", 32)+"/123;foo=owner")
	r.Header.Set("X-Omi-Wal-Coverage", "1")
	out := httptest.NewRecorder()
	f.handler.ServeHTTP(out, r)
	return out
}

func (f *postBench) check(t *testing.T, raw []byte, name, reason string) *httptest.ResponseRecorder {
	t.Helper()
	out := f.send(t, raw)
	want := f.Cases[name]
	if out.Code != want.Status || out.Body.String() != want.Body || out.Header().Get("Retry-After") != "" {
		t.Fatalf("%s got %d %s %v %v", name, out.Code, out.Body, out.Header(), f.logs)
	}
	for k, v := range want.Headers {
		if out.Header().Get(k) != v {
			t.Errorf("%s header %s got %q want %q", name, k, out.Header().Get(k), v)
		}
	}
	logs := strings.Join(f.logs, "\n")
	if strings.Contains(logs, recordOwner) || strings.Contains(logs, "foo=") || strings.Contains(logs, "target") {
		t.Fatal("identity in logs")
	}
	if reason != "" {
		if !strings.Contains(logs, "sync_upload_refused status=503 class=designed reason=record_wait_"+reason+" trace="+strings.Repeat("a", 32)) {
			t.Fatal(logs)
		}
	} else if strings.Contains(logs, "class=designed") {
		t.Fatal(logs)
	}
	return out
}

func TestRecordFastAPI(t *testing.T) {
	f := openRecord(t)
	f.store.Waits.conversation = true
	clearRecordMemo(t, f)
	f.target["source"] = "phone"
	f.put(t, recordTarget, f.target)
	f.check(t, f.Raw, "owner_context_mismatch", "owner_context_mismatch")
	f.target["source"] = "omi"
	f.put(t, recordTarget, f.target)
	f.check(t, f.Raw, "record_jobs_missing", "record_jobs_missing")
	key := conversationKey(recordOwner, "target")
	if got, ok, err := f.store.Waits.redis.Get(t.Context(), key); err != nil || !ok || got != "{}" || !strings.Contains(f.logs[0], "memo=off") {
		t.Fatalf("missing jobs changed the conversation memo: %q %v %v", got, err, f.logs)
	}
	if err := f.store.Waits.redis.SetEX(t.Context(), key, `{"reason":"reservation_pending"}`, time.Minute); err != nil {
		t.Fatal(err)
	}
	f.check(t, f.Raw, "memo", "reservation_pending")
	if !strings.Contains(f.logs[0], "memo=hit") {
		t.Fatal(f.logs)
	}
	f.target["record_wal_handoff_present"] = true
	f.target["record_audio_closed"] = false
	f.put(t, recordTarget, f.target)
	f.check(t, f.Raw, "audio_coverage_unproven", unproven)
	if !strings.Contains(f.logs[0], "path=settle") {
		t.Fatal(f.logs)
	}
	f.db.Mark(t, recordOwner, row{"wipe_status": "pending_deletion"})
	if out := f.send(t, f.Raw); out.Code != 403 {
		t.Fatal(out.Code)
	}
}

func TestRecordFreshFileAfterMissingJobs(t *testing.T) {
	f := openRecord(t)
	f.store.Waits.conversation = true
	clearRecordMemo(t, f)
	other := bytes.Clone(f.Raw)
	other[5]++
	f.check(t, other, "record_jobs_missing", "record_jobs_missing")
	// A pre-upgrade writer may still have a wait for the first file.
	if err := f.store.Waits.redis.SetEX(t.Context(), conversationKey(recordOwner, "target"), `{"reason":"record_jobs_missing"}`, 30*time.Second); err != nil {
		t.Fatal(err)
	}
	f.seedJobs(t)
	f.check(t, f.Raw, "alias", "")
	f.check(t, f.Raw, "alias", "")
	if f.reads.Load() != 1 {
		t.Fatal("fresh WAL must verify once and replay the same job")
	}
}

func TestRecordPCMAndMemo(t *testing.T) {
	f := openRecord(t)
	f.seedJobs(t)
	f.store.Waits.conversation = true
	f.store.Waits.precheck = 100
	cache := f.store.Waits.redis
	// The Python fixture fixes the content IDs across tests and repeated runs.
	keys := []string{coveragePrefix + f.Key}
	defer func() {
		if _, err := cache.Del(t.Context(), keys...); err != nil {
			t.Error(err)
		}
	}()
	clearRecordMemo(t, f)
	if err := cache.SetEX(t.Context(), coveragePrefix+f.Key, "1", time.Minute); err != nil {
		t.Fatal(err)
	}
	out := f.check(t, f.Raw, "hit", unproven)
	if !strings.Contains(out.Header().Get("X-Omi-Wal-Coverage"), f.Key) || f.reads.Load() != 0 {
		t.Fatal("missed Python memo")
	}
	other := bytes.Clone(f.Raw)
	other[5]++
	f.check(t, other, "miss", unproven)
	hit := f.check(t, other, "hit", unproven)
	if parts := strings.Split(hit.Header().Get("X-Omi-Wal-Coverage"), "."); len(parts) == 5 {
		keys = append(keys, coveragePrefix+parts[2])
	}
	if f.reads.Load() != 1 {
		t.Fatal("memo repeated storage")
	}
	f.job["revision"] = 2
	f.seedJobs(t)
	f.check(t, f.Raw, "alias", "")
	f.check(t, f.Raw, "alias", "")
	if f.reads.Load() != 2 {
		t.Fatal("alias replay re-read audio")
	}
	doc, err := f.db.Raw.Doc("users/" + recordOwner + "/sync_content_ledger/" + f.Content).Get(t.Context())
	if err != nil || doc.Data()["record_content_id"] != f.Record {
		t.Fatal("missing alias", err)
	}
	f.put(t, "users/"+recordOwner+"/deleted_conversations/target", row{"deleted": true})
	if f.send(t, f.Raw).Code != 409 {
		t.Fatal("replayed deleted recording")
	}
}

func TestRecordEnvelope(t *testing.T) {
	f := openRecord(t)
	f.seedJobs(t)
	f.target["record_wal_handoff_present"] = true
	f.put(t, recordTarget, f.target)
	receipt := row{"file_id": f.File, "size": len(f.Raw), "stored_size": len(f.Raw) + 32, "name": f.Name, "sha256": sha(string(f.Raw)), "generation": "7", "crc32c": "synthetic", "uri": "gs://fixture/record-wal/" + recordOwner + "/target/" + f.File + "/" + sha(string(f.Raw)) + ".bin.enc#7"}
	held := row{"owner_id": recordOwner, "conversation_id": "target", "privacy_generation": 3, "schema": schema, "version": 1, "kind": "record_wal_bundle", "job_id": f.Bundle, "source": "omi", "client_device_id": recordDevice, "data_protection_level": "enhanced", "state": "accepted", "files": []row{{"file_id": f.File, "receipt": receipt}}}
	f.put(t, intakes+"/"+f.Bundle, held)
	f.put(t, intakes+"/wal_file_"+f.File, row{"owner_id": recordOwner, "conversation_id": "target", "privacy_generation": 3, "kind": "record_wal_file", "schema": schema, "version": 1, "file_id": f.File, "receipt": receipt, "obligation": row{"state": "pending"}, "quota_bytes": 44, "outbox": row{"state": "pending"}})
	f.check(t, f.Raw, "miss", unproven)
	for _, key := range []string{"wal_capacity_global_v1", "wal_capacity_owner_" + sha(recordOwner)} {
		f.put(t, intakes+"/"+key, row{"schema": "record_wal_capacity_v1", "files": 1, "bytes": 44})
	}
	f.check(t, f.Raw, "covered", "")
	f.check(t, f.Raw, "covered", "")
	doc, err := f.db.Raw.Doc(intakes + "/wal_file_" + f.File).Get(t.Context())
	if err != nil || doc.Data()["quota_bytes"] != nil || doc.Data()["outbox"] != nil || field[row](doc.Data(), "obligation")["state"] != "settled" {
		t.Fatal("settlement incomplete", err)
	}
}

func TestRecordCoverageBoundaries(t *testing.T) {
	pcm := make([]byte, 32000)
	for i := range 16000 {
		v := int(8000 * math.Sin(float64(i)*0.08) * (1 + math.Sin(float64(i)*0.002)))
		binary.LittleEndian.PutUint16(pcm[2*i:], uint16(v))
	}
	parts := []row{{"segment_id": "a", "capture_at": 8.0, "duration_seconds": 0.4}, {"segment_id": "b", "capture_at": 8.4, "duration_seconds": 0.6}}
	fetch := func(_ context.Context, j row) ([]byte, error) {
		if j["segment_id"] == "a" {
			return pcm[:12800], nil
		}
		return pcm[12800:], nil
	}
	if ok, err := exact(t.Context(), wave(8, pcm), parts, fetch); !ok || err != nil {
		t.Fatal("split", err)
	}
	if ok, err := exact(t.Context(), wave(8, pcm), parts[:1], fetch); ok || err != nil {
		t.Fatal("tail acknowledged")
	}
	for _, tc := range []struct {
		at   float64
		size int
		want bool
	}{{8, 32000, true}, {8.2, 32000, true}, {8.6, 32000, false}, {8, 3200, false}} {
		ok, err := envelopeCovered(t.Context(), []session.Audio{wave(tc.at, pcm[:tc.size])}, parts, fetch)
		if err != nil || ok != tc.want {
			t.Errorf("%v got %v %v", tc, ok, err)
		}
	}
}

func clearRecordMemo(t *testing.T, f *postBench) {
	t.Helper()
	if err := f.store.Waits.redis.SetEX(t.Context(), conversationKey(recordOwner, "target"), "{}", time.Minute); err != nil {
		t.Fatal(err)
	}
}

func TestRecordFences(t *testing.T) {
	for _, name := range []string{"legal hold", "gate", "generation", "unknown owner", "erased", "bad tag", "stale settlement"} {
		t.Run(name, func(t *testing.T) {
			f := openRecord(t)
			f.store.Waits.conversation = true
			f.store.Waits.coverage = false
			clearRecordMemo(t, f)
			switch name {
			case "legal hold":
				f.put(t, "legal_holds/"+recordOwner, row{"active": true})
			case "gate":
				f.put(t, "legal_hold_deletion_gates/"+recordOwner, row{"state": "running"})
			case "generation":
				f.change.Store(true)
			case "unknown owner":
				f.target["record_lane_owner"] = "legacy_final_pass_v1"
				f.put(t, recordTarget, f.target)
			case "erased":
				f.job["audio_erased_at"] = 1234
			case "bad tag":
				f.Sealed[10] ^= 1
			case "stale settlement":
				f.put(t, "users/"+recordOwner+"/sync_content_ledger/"+f.Content, row{"job_id": "bp_" + f.Record, "dispatch_protocol": "batch_v1", duplicateField: row{}})
			}
			f.seedJobs(t)
			out := f.send(t, f.Raw)
			if out.Code != 409 && out.Code != 503 {
				t.Fatalf("%s got %d %s", name, out.Code, out.Body)
			}
			if name == "generation" || name == "bad tag" {
				if f.reads.Load() != 1 || strings.Contains(strings.Join(f.logs, " "), "class=designed") {
					t.Fatal(f.logs)
				}
			} else if f.reads.Load() != 0 {
				t.Fatal("read blocked audio")
			}
		})
	}
}

func TestRecordDuplicateReplay(t *testing.T) {
	f := openRecord(t)
	deadline := f.store.Clock.Now().Add(time.Hour)
	f.target["status"] = "completed"
	f.target["wal_duplicate_settled_v1"] = true
	f.target["finished_at"] = time.Unix(1800000001, 0)
	f.target["record_upload_revision"] = 4
	f.put(t, recordTarget, f.target)
	binding := sha(`[4,"2027-01-15T08:00:01+00:00","omi","android_abcdef01",null,"enhanced"]`)
	scope := sha("scope")
	job := "bp_" + f.Record
	f.put(t, "users/"+recordOwner+"/sync_content_ledger/"+f.Content, row{"job_id": job, "dispatch_protocol": "batch_v1", "expires_at": deadline, "record_content_id": f.Record,
		duplicateField: row{"privacy_generation": 3, "scope": scope, "file_ids": []string{f.File}}})
	f.put(t, intakes+"/wal_duplicate_terminal_"+job, row{"owner_id": recordOwner, "conversation_id": "target", "privacy_generation": 3, "kind": "wal_duplicate_terminal_v1", "binding": binding, "scope": scope, "expires_at": deadline, "reply": row{"job_id": job, "status": "completed", "total_files": 1, "total_segments": 1, "poll_after_ms": 0, "lane": "fresh"}})
	f.put(t, intakes+"/wal_duplicate_"+f.File, row{"owner_id": recordOwner, "conversation_id": "target", "privacy_generation": 3, "kind": duplicateField, "scope": scope, "expires_at": deadline})
	f.check(t, f.Raw, "alias", "")
	f.target["record_upload_revision"] = 5
	f.put(t, recordTarget, f.target)
	f.check(t, f.Raw, "receipt_status_missing", "receipt_status_missing")
}

// A receipt can outlive its unit rows. The answer must match an expired receipt.
func TestRecordExpiredUnits(t *testing.T) {
	const second = "second"
	for _, tc := range []struct {
		name, reason string
		ids          []string
		patch        row
		gone         bool
		receipt      row
	}{
		{name: "all gone", ids: []string{"", second}, gone: true, reason: "record_jobs_missing"},
		{name: "some gone", ids: []string{"", second}, reason: "record_jobs_missing"},
		{name: "new receipt", ids: []string{""}, patch: row{"state": "ready"}, reason: "receipt_status_missing"},
		{name: "other owner", ids: []string{""}, patch: row{"owner_id": "other"}},
		{name: "other generation", ids: []string{""}, patch: row{"privacy_generation": 2}},
		{name: "erased beside gone", ids: []string{"", second}, patch: row{"audio_erased_at": 1234}},
		{name: "lost early", ids: []string{"", second}, receipt: row{"accepted_at": float64(1800000100 - 45*24*3600 + 60)}},
		{name: "cancelled", ids: []string{""}, gone: true, receipt: row{"owner_cancelled_at": 1234.5}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := openRecord(t)
			f.store.Waits.conversation = true
			f.store.Waits.coverage = false
			clearRecordMemo(t, f)
			maps.Copy(f.job, tc.patch)
			f.seedJobs(t)
			tc.ids[0] = f.Segment
			receipt := row{"owner_id": recordOwner, "conversation_id": "target", "content_id": f.Record, "segment_ids": tc.ids, "total_files": 1, "lane": "fresh", "accepted_at": float64(1800000100 - 45*24*3600 - 60)}
			maps.Copy(receipt, tc.receipt)
			f.put(t, intakes+"/bp_"+f.Record, receipt)
			if tc.gone {
				if _, err := f.db.Raw.Doc("batch_pipeline_prod_jobs/" + f.Segment).Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			if tc.reason != "" {
				f.check(t, f.Raw, tc.reason, tc.reason)
			} else if out := f.send(t, f.Raw); out.Code != 503 || strings.Contains(strings.Join(f.logs, " "), "class=designed") {
				t.Fatalf("got %d %s %v", out.Code, out.Body, f.logs)
			}
			if tc.reason != "receipt_status_missing" && f.reads.Load() != 0 {
				t.Fatal("read audio without a complete record")
			}
			alias, err := f.db.Raw.Doc("users/" + recordOwner + "/sync_content_ledger/" + f.Content).Get(t.Context())
			if alias.Exists() {
				t.Fatal("acknowledged without proof", err)
			}
		})
	}
}
