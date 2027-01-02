package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionPrivacyUsesComputeAudienceAndSubject(t *testing.T) {
	t.Parallel()
	mux := http.NewServeMux()
	validate := func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
		if audience != "worker-audience" {
			t.Fatalf("audience = %q", audience)
		}
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: token}, nil
	}
	auth := batchComputeEndpoint{caller: authorizeBatchCompute(validate, "worker-audience", "trusted")}
	registerSessionPrivacy(mux, auth, sessionprivacy.Store{})
	for _, tc := range []struct {
		token string
		want  int
	}{{"", 401}, {"other", 403}, {"trusted", 400}} {
		for _, path := range []string{"", "/conversation-delete", "/conversation-close", "/account-erased"} {
			r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+path, strings.NewReader(`{"version":1}`))
			if tc.token != "" {
				r.Header.Set("Authorization", "Bearer "+tc.token)
			}
			w := httptest.NewRecorder()
			mux.ServeHTTP(w, r)
			if w.Code != tc.want {
				t.Errorf("%s token %q got %d, want %d", path, tc.token, w.Code, tc.want)
			}
		}
	}
}

func TestConversationCloseAnswersWhetherSpeechWaits(t *testing.T) {
	t.Parallel()
	s, privacy, pool, q := openSessionHTTPTestStores(t)
	validate := func(context.Context, string, string) (*idtoken.Payload, error) {
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: "trusted"}, nil
	}
	mux := http.NewServeMux()
	registerSessionPrivacy(mux, batchComputeEndpoint{caller: authorizeBatchCompute(validate, "worker-audience", "trusted")}, privacy)
	var chunk session.Chunk
	if err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		chunk = admitPrivacyTestChunk(t, s, sc.Admitting(), 100, session.GPU)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	ask := func(want int) {
		t.Helper()
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+"/conversation-close",
			strings.NewReader(fmt.Sprintf(`{"version":1,"uid":"owner","conversation_id":%q}`, chunk.SessionID)))
		r.Header.Set("Authorization", "Bearer token")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("close = %d, want %d", w.Code, want)
		}
	}
	ask(http.StatusConflict)
	if _, err := pool.Exec(t.Context(), "UPDATE session_chunks SET state='complete'"); err != nil {
		t.Fatal(err)
	}
	ask(http.StatusNoContent)
	// Audio right after the closed session starts its own.
	if err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		if later := admitPrivacyTestChunk(t, s, sc.Admitting(), 101, session.GPU); later.SessionID == chunk.SessionID {
			t.Fatal("new audio joined a closed session")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations(t *testing.T) {
	t.Parallel()
	s, privacy, pool, q := openSessionHTTPTestStores(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		pending := admitPrivacyTestChunk(t, s, a, 100, session.Modulate)
		admitPrivacyTestChunk(t, s, a, 101, session.GPU)
		admitPrivacyTestChunk(t, s, a, 102, session.GPU)
		leases, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(leases) != 2 {
			t.Fatalf("claims = %+v, %v", leases, err)
		}
		paid, unpaid := leases[0], leases[1]
		if granted, err := s.Authorize(ctx, a, paid.Chunk.Key, paid.Reservation()); err != nil || !granted {
			t.Fatalf("initial grant = %t, %v", granted, err)
		}
		notice := sessionprivacy.Notice{UID: a.Tenant(), Revision: time.Unix(1234, 0), Refused: true}
		for range 2 {
			if err := privacy.Apply(ctx, notice); err != nil {
				return err
			}
		}
		if err := privacy.Admit(ctx, a.Tenant(), []sessionprivacy.Capture{{Start: 200, End: 201}}, 0, func() error {
			t.Fatal("refused owner's audio reached staging")
			return nil
		}); !errors.Is(err, queue.ErrErased) {
			t.Fatalf("edge admission = %v", err)
		}
		if _, _, err := s.Admit(ctx, a, pending); !errors.Is(err, queue.ErrErased) {
			t.Fatalf("store admission = %v", err)
		}
		for _, route := range []session.Route{session.GPU, session.Modulate} {
			if claims, err := s.Claim(ctx, route, 2, 10, time.Minute); err != nil || len(claims) != 0 {
				t.Fatalf("refused owner claimed on %s: %+v, %v", route, claims, err)
			}
		}
		if changed, err := s.Settle(ctx, a, paid.Chunk.Key, paid.Reservation(), session.Result{Paid: true}); !errors.Is(err, session.ErrLease) || changed {
			t.Fatalf("late settlement after refusal = %t, %v", changed, err)
		}
		// Model a claim with a snapshot from before the refusal committed.
		// Authorization must still check policy independently of revocation.
		if _, err := pool.Exec(ctx, `UPDATE session_chunks SET state='reserved',reservation=$2,
			reserved_at=clock_timestamp(),lease_until=clock_timestamp()+interval '1 minute'
			WHERE uid='owner' AND chunk_key=$1`, pending.Key, "raced"); err != nil {
			return err
		}
		if granted, err := s.Authorize(ctx, a, pending.Key, "raced"); err != nil || granted {
			t.Fatalf("refused owner authorized = %t, %v", granted, err)
		}
		notice.Revision = notice.Revision.Add(time.Second)
		notice.Refused = false
		if err := privacy.Apply(ctx, notice); err != nil {
			return err
		}
		if granted, err := s.Authorize(ctx, a, unpaid.Chunk.Key, unpaid.Reservation()); err != nil || granted {
			t.Fatalf("revoked token authorized after restore = %t, %v", granted, err)
		}
		if fresh, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute); err != nil || len(fresh) != 1 ||
			fresh[0].Chunk.Key != unpaid.Chunk.Key || fresh[0].Token == unpaid.Token {
			t.Fatalf("restored claim = %+v, %v", fresh, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if worked, err := privacy.Purge(ctx, sessionprivacy.Eraser{}); worked || err != nil {
		t.Fatalf("grace period scheduled destructive cleanup: %t, %v", worked, err)
	}
	var calls int
	if err := pool.QueryRow(ctx, "SELECT COALESCE(sum(paid_calls),0) FROM owner_usage WHERE uid='owner'").Scan(&calls); err != nil || calls != 0 {
		t.Fatalf("paid calls = %d, %v", calls, err)
	}
}

type refusedVendor struct{ calls int }

func (v *refusedVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	v.calls++
	return speech.Transcript{}, nil
}

func TestWorkerPurgesRefusedStaging(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	s, privacy, pool, q := openSessionHTTPTestStores(t)
	mux := http.NewServeMux()
	auth := batchComputeEndpoint{caller: authorizeBatchCompute(
		func(context.Context, string, string) (*idtoken.Payload, error) {
			return &idtoken.Payload{Issuer: "accounts.google.com", Subject: "trusted"}, nil
		}, "worker-audience", "trusted")}
	registerSessionPrivacy(mux, auth, privacy)
	notice := func(uid, revision, state string, purge bool) {
		t.Helper()
		body := fmt.Sprintf(`{"version":1,"uid":%q,"revision":%q,"generation":1,"state":%q,"deleting":false,"purge_staging":%t}`,
			uid, revision, state, purge)
		r := httptest.NewRequestWithContext(ctx, http.MethodPost, sessionPrivacyPath, strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer fixture")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != http.StatusNoContent {
			t.Fatalf("privacy notice = %d %s", w.Code, w.Body.String())
		}
	}
	const refused, allowed = "2026-12-05T02:00:00Z", "2026-12-05T02:00:01Z"
	var prefixes []string
	staging := make(map[string]bool)
	stage := func(chunk session.Chunk) {
		prefix := fmt.Sprintf("batch-pipeline/batch_pipeline_dev/session-staging/owners/%x/%s/",
			sha256.Sum256([]byte(chunk.UID)), chunk.Key)
		prefixes = append(prefixes, prefix)
		staging[prefix] = true
	}
	if err := q.Tenant(ctx, "e2ee-owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		stage(admitPrivacyTestChunk(t, s, a, 100, session.GPU))
		stage(admitPrivacyTestChunk(t, s, a, 101, session.GPU))
		stage(admitPrivacyTestChunk(t, s, a, 102, session.Modulate))
		stage(admitPrivacyTestChunk(t, s, a, 104, session.GPU))
		leases, err := s.Claim(ctx, session.GPU, 3, 10, time.Minute)
		if err != nil || len(leases) != 3 {
			t.Fatalf("initial leases = %+v, %v", leases, err)
		}
		paid, unpaid, expired := leases[0], leases[1], leases[2]
		if granted, err := s.Authorize(ctx, a, paid.Chunk.Key, paid.Reservation()); err != nil || !granted {
			t.Fatalf("initial grant = %t, %v", granted, err)
		}
		if granted, err := s.Authorize(ctx, a, expired.Chunk.Key, expired.Reservation()); err != nil || !granted {
			t.Fatalf("grant for abandoned worker = %t, %v", granted, err)
		}
		if _, err := pool.Exec(ctx, `UPDATE session_chunks SET lease_until=statement_timestamp()
			WHERE uid=$1 AND chunk_key=$2`, a.Tenant(), expired.Chunk.Key); err != nil {
			t.Fatal(err)
		}
		if err := s.ExpireAuthorized(ctx, 1); err != nil {
			t.Fatal(err)
		}
		notice(a.Tenant(), refused, "refused", false)
		notice(a.Tenant(), refused, "refused", true)
		notice(a.Tenant(), refused, "refused", true)
		notice(a.Tenant(), "2026-12-05T01:59:59Z", "allowed", false)
		if granted, err := s.Authorize(ctx, a, unpaid.Chunk.Key, unpaid.Reservation()); err != nil || granted {
			t.Fatalf("unpaid lease authorized after refusal: %t, %v", granted, err)
		}
		if changed, err := s.Settle(ctx, a, paid.Chunk.Key, paid.Reservation(), session.Result{Paid: true}); !errors.Is(err, session.ErrLease) || changed {
			t.Fatalf("late settlement = %t, %v", changed, err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if err := q.Tenant(ctx, "sync-off-owner", func(sc *queue.Scope) error {
		stage(admitPrivacyTestChunk(t, s, sc.Admitting(), 103, session.Soniox))
		notice(sc.Admitting().Tenant(), refused, "refused", true)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	// Drive the real worker purge and storage adapter against a disposable
	// versioned endpoint. Each failed list is retried by the durable worker.
	failedList := false
	var removed []string
	var storageMu sync.Mutex
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		storageMu.Lock()
		defer storageMu.Unlock()
		switch r.Method {
		case http.MethodGet:
			prefix := r.URL.Query().Get("prefix")
			if !slices.Contains(prefixes, strings.Replace(prefix, "/session-held/owners/", "/session-staging/owners/", 1)) || r.URL.Query().Get("versions") != "true" {
				t.Errorf("unexpected purge scope: %q", prefix)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			if !failedList {
				failedList = true
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			w.Header().Set("Content-Type", "application/json")
			body := `{}`
			if staging[prefix] {
				body = fmt.Sprintf(`{"items":[{"name":%q,"generation":"7"}]}`, prefix+"audio")
			}
			if _, err := w.Write([]byte(body)); err != nil {
				t.Error(err)
			}
		case http.MethodDelete:
			_, object, _ := strings.Cut(r.URL.Path, "/o/")
			prefix := strings.TrimSuffix(object, "audio")
			if !staging[prefix] || r.URL.Query().Get("generation") != "7" || r.URL.Query().Get("ifGenerationMatch") != "7" {
				t.Errorf("invalid version deletion: %s", r.URL)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			delete(staging, prefix)
			removed = append(removed, prefix)
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
	}))
	defer server.Close()
	client, clientErr := gcs.NewService(ctx, option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if clientErr != nil {
		t.Fatal(clientErr)
	}
	objects := batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}
	purger := sessionPurger{store: privacy, objects: objects, gate: noHold, purgeMetrics: newPurgeMetrics(prometheus.NewRegistry())}
	worker := sessionGPU{queue: q, store: s, objects: objects, lease: time.Minute}
	vendor := &refusedVendor{}
	checkDispatch := func() {
		t.Helper()
		leases, err := worker.Pull(ctx, batch.PullRequest{Limit: 2, BackfillSlots: 2, MaxItemSeconds: 10})
		if err != nil || len(leases) != 0 {
			t.Fatalf("GPU dispatch = %+v, %v", leases, err)
		}
		for _, route := range []session.Route{session.Modulate, session.Soniox} {
			if err := worker.vendorPass(ctx, route, vendor); err != nil || vendor.calls != 0 {
				t.Fatalf("vendor dispatch on %s: calls=%d, %v", route, vendor.calls, err)
			}
		}
	}
	checkDispatch()
	if err := purger.pass(ctx); err == nil {
		t.Fatal("storage failure was lost")
	}
	checkSessionFailures(t, purger.failures.WithLabelValues("cleanup", "staging_list"), 1)
	for _, uid := range []string{"e2ee-owner", "sync-off-owner"} {
		notice(uid, allowed, "allowed", false)
		notice(uid, refused, "refused", true)
	}
	checkDispatch()
	if err := purger.pass(ctx); err != nil {
		t.Fatal(err)
	}
	var paidAndRetry int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM session_chunks WHERE state='failed'
		AND object_uri IS NOT NULL AND staging_purge_at>clock_timestamp()`).Scan(&paidAndRetry); err != nil || paidAndRetry != 2 {
		t.Fatalf("in-flight lease and failed storage retry = %d, %v", paidAndRetry, err)
	}
	if _, err := pool.Exec(ctx, "UPDATE session_chunks SET staging_purge_at=clock_timestamp() WHERE staging_purge_at IS NOT NULL"); err != nil {
		t.Fatal(err)
	}
	if err := purger.pass(ctx); err != nil {
		t.Fatal(err)
	}
	storageMu.Lock()
	deleted, remaining := len(removed), len(staging)
	storageMu.Unlock()
	if deleted != len(prefixes) || remaining != 0 {
		t.Fatalf("object cleanup: removed=%d remaining=%d", deleted, remaining)
	}
	var receipts, paidCalls int
	if err := pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_chunks WHERE state='failed'
		AND object_uri IS NULL AND staging_purge_at IS NULL), (SELECT COALESCE(sum(paid_calls),0) FROM owner_usage)`).Scan(&receipts, &paidCalls); err != nil ||
		receipts != len(prefixes) || paidCalls != 0 {
		t.Fatalf("terminal receipts=%d paid calls=%d, %v", receipts, paidCalls, err)
	}
	checkDispatch()
	// No object store is needed to replay a purged upload's retained receipt.
	intake := session.Intake{Queue: q, Store: s}
	replay, inserted, err := intake.Admit(ctx, "e2ee-owner", session.Audio{
		Bytes: []byte("clip"), CaptureStart: 100, Duration: 1, Route: session.GPU,
	})
	if err != nil || inserted || replay.State != session.Failed || replay.Object.URI != "" {
		t.Fatalf("purged upload replay = %+v, inserted=%t, %v", replay, inserted, err)
	}
}

func admitPrivacyTestChunk(t *testing.T, s *sessionstore.Store, a queue.Admitting, capture float64, route session.Route) session.Chunk {
	t.Helper()
	uid := a.Tenant()
	key := session.Key(uid, capture, sha256.Sum256([]byte("clip")))
	c, _, err := s.Admit(t.Context(), a, session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
		State: session.Pending, Route: route, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestSessionPrivacyAccountErased(t *testing.T) {
	t.Parallel()
	_, privacy, pool, _ := openSessionHTTPTestStores(t)
	validate := func(context.Context, string, string) (*idtoken.Payload, error) {
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: "trusted"}, nil
	}
	mux := http.NewServeMux()
	registerSessionPrivacy(mux, batchComputeEndpoint{caller: authorizeBatchCompute(validate, "worker-audience", "trusted")}, privacy)
	ask := func(want int) {
		t.Helper()
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+"/account-erased",
			strings.NewReader(`{"version":1,"uid":"owner"}`))
		r.Header.Set("Authorization", "Bearer token")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != want || (want == http.StatusNoContent && w.Header().Get("Cache-Control") != "no-store") {
			t.Fatalf("account-erased = %d, headers %v, want %d", w.Code, w.Header(), want)
		}
	}
	ask(http.StatusNoContent)
	if err := privacy.EnqueueConversation(t.Context(), "owner", "conv"); err != nil {
		t.Fatal(err)
	}
	ask(http.StatusConflict)
	pool.Close()
	ask(http.StatusServiceUnavailable)
}
