package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const uploadOwner = "fixture-owner"

type originalObjects struct {
	mu             sync.Mutex
	staged         map[session.IdempotencyKey][]byte
	attempts, fail int
	afterOriginal  func()
}

func (o *originalObjects) Stage(ctx context.Context, a queue.Admitting, k session.IdempotencyKey, b []byte) (session.ObjectRef, error) {
	ref, _, err := o.StageCreated(ctx, a, k, b)
	return ref, err
}

func (o *originalObjects) StageCreated(_ context.Context, a queue.Admitting, k session.IdempotencyKey, b []byte) (session.ObjectRef, bool, error) {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.attempts++
	if o.fail == o.attempts {
		return session.ObjectRef{}, false, errors.New("staging interrupted")
	}
	if a.Tenant() != uploadOwner {
		return session.ObjectRef{}, false, errors.New("wrong tenant")
	}
	_, exists := o.staged[k]
	if !exists {
		o.staged[k] = bytes.Clone(b)
	}
	if bytes.HasPrefix(b, []byte("WAL1")) && o.afterOriginal != nil {
		o.afterOriginal()
	}
	return session.ObjectRef{URI: "gs://fixture/" + string(k), Generation: 7}, !exists, nil
}

func (o *originalObjects) Open(_ context.Context, _ queue.Admitting, k session.IdempotencyKey, r session.ObjectRef) ([]byte, error) {
	o.mu.Lock()
	defer o.mu.Unlock()
	if r.Generation != 7 {
		return nil, errors.New("generation not pinned")
	}
	return o.staged[k], nil
}

func (o *originalObjects) Delete(_ context.Context, _ queue.Admitting, k session.IdempotencyKey, r session.ObjectRef) error {
	o.mu.Lock()
	defer o.mu.Unlock()
	if r.Generation != 7 {
		return errors.New("wrong generation")
	}
	delete(o.staged, k)
	return nil
}

type uploadFixture struct {
	Manifest string            `json:"manifest"`
	Case     string            `json:"case"`
	Content  string            `json:"content_id"`
	Files    map[string][]byte `json:"files"`
	Start    map[string]any    `json:"start"`
	Digests  []string          `json:"digests"`
	Error    string            `json:"error"`
}

func recordedUploads(t *testing.T) []uploadFixture {
	t.Helper()
	raw, err := os.ReadFile("../../internal/adapters/syncintake/testdata/uploads.json")
	var fixtures struct {
		Uploads []uploadFixture `json:"uploads"`
	}
	if err != nil || json.Unmarshal(raw, &fixtures) != nil || len(fixtures.Uploads) < 5 {
		t.Fatal("missing Python fixtures", err)
	}
	return fixtures.Uploads
}

type uploads struct {
	db      docstoretest.Bench
	b       *batch
	objects *originalObjects
	handler http.Handler
}

func (f *uploads) put(t *testing.T, path string, data map[string]any) {
	t.Helper()
	if _, err := f.db.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func openUpload(t *testing.T) uploads {
	t.Helper()
	t.Setenv("SYNC_CONTENT_ID_SECRET", "fixture")
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("SYNC_BACKFILL_ENABLED", "true")
	t.Setenv("SYNC_LEDGER_FENCE_MODE", "active")
	t.Setenv("FAIR_USE_ENABLED", "false")
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	if err = sessionstore.New(pool, h.Store).Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err = sessionprivacy.New(pool).Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	f := uploads{db: docstoretest.Open(t), objects: &originalObjects{staged: make(map[session.IdempotencyKey][]byte)}}
	f.b = &batch{jobs: h.Store, audioPool: pool, uploadPool: pool, docs: f.db.Store, uploadObjects: f.objects, secret: strings.Repeat("a", 32), redis: &redisx.Client{}}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner)))
	f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "enhanced", "new_free_transcription_grant": true})
	f.put(t, "batch_pipeline_prod_owners/"+hash, map[string]any{"batch_engine": "go", "batch_engine_epoch": 2, "go_batch_external": true})
	f.put(t, "batch_pipeline_privacy/"+hash, map[string]any{"generation": 1, "go_batch_custody": true})
	f.put(t, "rollout_cohorts/_ramp", map[string]any{"envs": map[string]any{"prod": map[string]any{"percents": map[string]any{"go-batch-bucket-percent": 100}}}})
	f.bind(t)
	return f
}

func (f *uploads) bind(t *testing.T) {
	t.Helper()
	u, err := f.b.uploadUnit(clock.Fixed{T: time.Unix(1800000100, 0)})
	if err != nil {
		t.Fatal(err)
	}
	f.handler = apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
}

func (f *uploads) post(t *testing.T, item uploadFixture, query string) *httptest.ResponseRecorder {
	t.Helper()
	var body bytes.Buffer
	w := multipart.NewWriter(&body)
	for name, raw := range item.Files {
		part, err := w.CreateFormFile("files", name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write(raw); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files"+query, &body)
	req.Header.Set("Content-Type", w.FormDataContentType())
	if query == "?conversation_id=live" {
		req.Header.Set("X-App-Platform", "iOS")
		req.Header.Set("X-Device-Id-Hash", "0123abcd")
		req.Header.Set("X-Omi-Sync-Capture-Manifest", item.Manifest)
	}
	req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
	out := httptest.NewRecorder()
	f.handler.ServeHTTP(out, req)
	return out
}

func (f *uploads) counts(t *testing.T, receipts, chunks int) {
	t.Helper()
	var gotRows, gotChunks int
	err := f.b.audioPool.QueryRow(t.Context(), `SELECT (SELECT count(*) FROM session_external_receipts WHERE committed),
		(SELECT count(*) FROM session_chunks)`).Scan(&gotRows, &gotChunks)
	if err != nil || gotRows != receipts || gotChunks != chunks {
		t.Fatalf("receipts %d, chunks %d, error %v", gotRows, gotChunks, err)
	}
}

func TestSyncUploadRecorded(t *testing.T) {
	for _, item := range recordedUploads(t) {
		t.Run(item.Case, func(t *testing.T) {
			f := openUpload(t)
			out := f.post(t, item, "")
			if item.Case == "opus" && opusdec.Version() == "" {
				if out.Code != 503 || len(f.objects.staged) != 0 {
					t.Fatalf("missing decoder: %d %s", out.Code, out.Body)
				}
				f.counts(t, 0, 0)
				return
			}
			if item.Error != "" {
				if out.Code != 400 || !strings.Contains(out.Body.String(), item.Error) || len(f.objects.staged) != 0 {
					t.Fatalf("invalid: %d %s, objects=%d", out.Code, out.Body, len(f.objects.staged))
				}
				f.counts(t, 0, 0)
				return
			}
			var got map[string]any
			if out.Code != 202 || json.Unmarshal(out.Body.Bytes(), &got) != nil || !maps.Equal(got, item.Start) {
				t.Fatalf("got %d %s want %v", out.Code, out.Body, item.Start)
			}
			wal := f.objects.staged[session.OriginalKey(item.Content, 2)]
			for name, raw := range item.Files {
				if !bytes.Contains(wal, []byte(name)) || !bytes.Contains(wal, raw) {
					t.Fatal("missing exact WAL")
				}
			}
			for _, digest := range item.Digests {
				found := false
				for _, raw := range f.objects.staged {
					if fmt.Sprintf("%x", sha256.Sum256(raw)) == digest {
						found = true
					}
				}
				// Silent chunks commit their WAV digest in the handle without staging speech.
				if !found && item.Case != "silence" && item.Case != "opus" {
					t.Fatal("WAV differs from Python")
				}
			}
			stages := f.objects.attempts
			retry := f.post(t, item, "")
			if retry.Code != 202 || !strings.Contains(retry.Body.String(), fmt.Sprint(got["job_id"])) || stages != f.objects.attempts {
				t.Fatalf("retry %d %s", retry.Code, retry.Body)
			}
			f.counts(t, 1, len(item.Digests))
		})
	}
}

func TestSyncUploadRefusals(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, name := range []string{"deleting", "delete-during-stage", "rollback", "record", "repair", "prior", "disabled", "byok", "privacy", "sealed"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			query := ""
			mark := func() { f.db.Mark(t, uploadOwner, map[string]any{"wipe_status": "pending"}) }
			switch name {
			case "deleting":
				mark()
			case "delete-during-stage":
				f.objects.afterOriginal = mark
			case "rollback":
				f.put(t, "rollout_cohorts/_ramp", map[string]any{})
			case "record":
				query = "?conversation_id=test"
				f.put(t, "users/"+uploadOwner+"/conversations/test", map[string]any{"record_lane_owner": "batch_live_v1"})
			case "repair":
				query = "?repair_job_id=other"
			case "prior":
				f.put(t, "users/"+uploadOwner+"/sync_content_ledger/"+item.Content, map[string]any{"status": "completed"})
			case "disabled":
				f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": false})
			case "byok":
				f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "standard", "byok": map[string]any{"active": true}})
			case "privacy":
				if err := sessionprivacy.New(f.b.audioPool).Apply(t.Context(), sessionprivacy.Notice{UID: uploadOwner, Revision: time.Unix(1800000100, 0), Refused: true}); err != nil {
					t.Fatal(err)
				}
			case "sealed":
				if _, err := sessionstore.New(f.b.audioPool, f.b.jobs).SealEpoch(t.Context(), uploadOwner, 2); err != nil {
					t.Fatal(err)
				}
			}
			out := f.post(t, item, query)
			if out.Code != 503 && out.Code != 409 || len(f.objects.staged) != 0 {
				t.Fatalf("refusal %d %s objects %d", out.Code, out.Body, len(f.objects.staged))
			}
			f.counts(t, 0, 0)
		})
	}
}

func TestSyncUploadConcurrentAndPartial(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[2]
	f.objects.fail = 3
	out := f.post(t, item, "")
	var want struct {
		Unavailable map[string]string `json:"unavailable"`
	}
	var body map[string]string
	raw, err := os.ReadFile("../../internal/adapters/syncintake/testdata/uploads.json")
	if err != nil || json.Unmarshal(raw, &want) != nil || json.Unmarshal(out.Body.Bytes(), &body) != nil || !maps.Equal(body, want.Unavailable) {
		t.Fatalf("refusal differs from Python: %s", out.Body)
	}
	if out.Code != 503 || out.Header().Get("Retry-After") != "30" {
		t.Fatalf("partial %d %s", out.Code, out.Body)
	}
	f.counts(t, 0, 0)
	if len(f.objects.staged) != 0 {
		t.Fatal("partial failure left objects")
	}
	var group sync.WaitGroup
	for range 3 {
		group.Go(func() {
			r := f.post(t, item, "")
			if r.Code != 202 || !strings.Contains(r.Body.String(), fmt.Sprint(item.Start["job_id"])) {
				t.Errorf("retry %d %s", r.Code, r.Body)
			}
		})
	}
	group.Wait()
	f.counts(t, 1, 2)
	if len(f.objects.staged) != 3 {
		t.Fatal("staging generations not reused")
	}
}

func TestSyncUploadCustodyBoundaries(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, name := range []string{"sealed-in-flight", "handback", "corrupt-existing", "vendor", "e2ee", "no-grant", "clock-run", "standby", "paused"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			switch name {
			case "sealed-in-flight":
				f.objects.afterOriginal = func() {
					if _, err := sessionstore.New(f.b.audioPool, f.b.jobs).SealEpoch(t.Context(), uploadOwner, 2); err != nil {
						t.Fatal(err)
					}
				}
			case "handback":
				f.objects.afterOriginal = func() {
					f.put(t, fmt.Sprintf("batch_pipeline_prod_owners/%x", sha256.Sum256([]byte(uploadOwner))), map[string]any{"go_batch_external": true, "batch_engine_epoch": 2, "batch_engine": "to_python"})
				}
			case "corrupt-existing":
				f.objects.staged[session.OriginalKey(item.Content, 2)] = []byte("prior generation")
			case "e2ee", "vendor", "no-grant":
				user := map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "standard", "new_free_transcription_grant": name != "no-grant"}
				if name == "vendor" {
					user["language"] = "ja"
				}
				if name == "e2ee" {
					user["data_protection_level"] = "e2ee"
				}
				f.put(t, "users/"+uploadOwner, user)
			case "clock-run":
				clockItem := item
				for _, raw := range item.Files {
					clockItem.Files = map[string][]byte{"audio_omimobilebatch_pcm16_16000_clke2_1800000000.bin": raw}
				}
				if out := f.post(t, clockItem, ""); out.Code != 503 || len(f.objects.staged) != 0 {
					t.Fatalf("clock recovery: %d", out.Code)
				}
				f.counts(t, 0, 0)
				return
			case "standby", "paused":
				if name == "standby" {
					t.Setenv("SYNC_LEDGER_FENCE_MODE", "standby")
				} else {
					t.Setenv("SYNC_BACKFILL_ENABLED", "false")
				}
				f.bind(t)
			}
			out := f.post(t, item, "")
			if out.Code != 503 && out.Code != 409 {
				t.Fatalf("refusal %d %s", out.Code, out.Body)
			}
			if name == "corrupt-existing" {
				if string(f.objects.staged[session.OriginalKey(item.Content, 2)]) != "prior generation" {
					t.Fatal("reused generation removed")
				}
			} else if len(f.objects.staged) != 0 {
				t.Fatal("unexpected staged audio")
			}
			f.counts(t, 0, 0)
		})
	}
}

func TestSyncUploadTargetFence(t *testing.T) {
	const root = "users/" + uploadOwner + "/"
	item := recordedUploads(t)[0]
	for _, name := range []string{"tombstone", "late", "merge", "chain", "cycle", "missing", "deleted-target"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			f.put(t, root+"conversations/a", map[string]any{"deleted": false})
			tomb := func() {
				f.put(t, root+"deleted_conversations/a", map[string]any{"deleted_at": time.Unix(1800000000, 0)})
			}
			donor := func(from, to string) {
				f.put(t, root+"conversations/"+from, map[string]any{"deleted": true, "sync_merged_into": to})
			}
			switch name {
			case "tombstone":
				tomb()
			case "late":
				f.objects.afterOriginal = tomb
			case "missing":
				donor("a", "gone")
			case "cycle":
				donor("a", "b")
				donor("b", "a")
			default:
				donor("a", "c")
				if name == "chain" {
					donor("a", "b")
					donor("b", "c")
				}
				f.put(t, root+"conversations/c", map[string]any{"deleted": false})
				if name == "deleted-target" {
					f.put(t, root+"deleted_conversations/c", map[string]any{"deleted": true})
				}
			}
			out := f.post(t, item, "?conversation_id=a")
			if name == "merge" || name == "chain" {
				var target string
				err := f.b.audioPool.QueryRow(t.Context(), `SELECT metadata->>'conversation_id' FROM session_chunks`).Scan(&target)
				if out.Code != 202 || err != nil || target != "c" {
					t.Fatalf("status %d bound to %q: %v", out.Code, target, err)
				}
				return
			}
			if out.Code != 409 || len(f.objects.staged) != 0 {
				t.Fatalf("target fence %d: %s", out.Code, out.Body)
			}
			f.counts(t, 0, 0)
		})
	}
}

func TestSyncSilentPurge(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[4]
	f.put(t, "users/"+uploadOwner+"/conversations/quiet", map[string]any{"deleted": false})
	if out := f.post(t, item, "?conversation_id=quiet"); out.Code != 202 || len(f.objects.staged) != 1 {
		t.Fatalf("silent admission %d %s", out.Code, out.Body)
	}
	privacy := sessionprivacy.New(f.b.audioPool)
	if err := privacy.EnqueueConversation(t.Context(), uploadOwner, "quiet"); err != nil {
		t.Fatal(err)
	}
	remove := func(_ context.Context, uid, key string) error {
		if uid != uploadOwner || key == "" {
			return errors.New("wrong deletion scope")
		}
		delete(f.objects.staged, session.IdempotencyKey(key))
		return nil
	}
	for range 2 {
		if ok, err := privacy.Purge(t.Context(), remove, nil); !ok || err != nil {
			t.Fatal(ok, err)
		}
	}
	if len(f.objects.staged) != 0 {
		t.Fatal("silent original survived purge")
	}
	f.counts(t, 1, 0)
}

func TestSyncUploadClockSkewAndDefaults(t *testing.T) {
	for _, skew := range []int{1, 600, 601} {
		t.Run(fmt.Sprint(skew), func(t *testing.T) {
			f := openUpload(t)
			f.put(t, "users/"+uploadOwner, map[string]any{"new_free_transcription_grant": true})
			item := recordedUploads(t)[0]
			name := fmt.Sprintf("audio_omimobilebatch_pcm16_16000_%d.bin", 1800000100+skew)
			item.Files = map[string][]byte{name: item.Files["audio_omimobilebatch_pcm16_16000_1800000000.bin"]}
			out := f.post(t, item, "")
			if skew > 600 {
				if out.Code != 400 || len(f.objects.staged) != 0 {
					t.Fatalf("untrusted skew: %d", out.Code)
				}
				return
			}
			var end float64
			var id string
			err := f.b.audioPool.QueryRow(t.Context(), `SELECT capture_end_s,content_id FROM session_chunks JOIN session_external_receipts USING(uid)`).Scan(&end, &id)
			if out.Code != 202 || err != nil || end != 1800000100 || !bytes.Contains(f.objects.staged[session.OriginalKey(id, 2)], []byte(name)) {
				t.Fatalf("capture end %f status %d: %v", end, out.Code, err)
			}
		})
	}
}

func TestSyncFreshRestrictions(t *testing.T) {
	item := recordedUploads(t)[0]
	now := time.Unix(1800000100, 0).UTC()
	for _, name := range []string{"expired", "below", "daily", "three-day", "weekly", "exempt", "malformed", "unlimited"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			f.b.redis = redistest.Open(t, os.Getenv)
			t.Setenv("FAIR_USE_ENABLED", "true")
			t.Setenv("FAIR_USE_KILL_SWITCH", "false")
			t.Setenv("FAIR_USE_EXEMPT_UIDS", "")
			t.Setenv("MAX_DAILY_AUDIO_HOURS", "30")
			f.put(t, "users/"+uploadOwner+"/conversations/live", map[string]any{"client_device_id": "ios_0123abcd", "started_at": now.Add(-time.Minute)})
			var until any = now.Add(300 * time.Second)
			age, ms := time.Hour, 7200001
			switch name {
			case "expired":
				until = now.Add(-time.Second)
			case "malformed":
				until = "unknown"
			case "below":
				ms = 7200000
			case "three-day":
				age, ms = 48*time.Hour, 28800001
			case "weekly":
				age, ms = 100*time.Hour, 36000001
			case "exempt":
				t.Setenv("FAIR_USE_EXEMPT_UIDS", uploadOwner)
			case "unlimited":
				f.put(t, "users/"+uploadOwner, map[string]any{"subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": int64(1900000000)}})
			}
			f.put(t, "users/"+uploadOwner+"/fair_use_state/current", map[string]any{"stage": "restrict", "restrict_until": until})
			z, h := "fair_use:v2:speech:sync_fresh:"+uploadOwner, "fair_use:v2:bucket:sync_fresh:"+uploadOwner
			member := redistest.Unique(t, "minute-")
			do := func(args ...string) {
				if _, err := f.b.redis.Do(t.Context(), args...); err != nil {
					t.Fatal(err)
				}
			}
			do("ZADD", z, fmt.Sprint(now.Add(-age).Unix()), member)
			defer do("ZREM", z, member)
			do("HSET", h, member, fmt.Sprint(ms))
			defer do("HDEL", h, member)
			f.bind(t)
			out := f.post(t, item, "?conversation_id=live")
			if name == "daily" || name == "three-day" || name == "weekly" {
				if out.Code != 429 || out.Header().Get("Retry-After") != "300" || len(f.objects.staged) > 0 {
					t.Fatalf("restriction %d %s", out.Code, out.Body)
				}
			} else if out.Code != 202 || !strings.Contains(out.Body.String(), `"lane":"fresh"`) {
				t.Fatalf("fresh %d %s", out.Code, out.Body)
			}
		})
	}
}
