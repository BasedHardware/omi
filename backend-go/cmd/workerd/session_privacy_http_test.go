package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionPrivacyUsesComputeAudienceAndSubject(t *testing.T) {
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
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath, strings.NewReader(`{"version":1}`))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != tc.want {
			t.Errorf("token %q got %d, want %d", tc.token, w.Code, tc.want)
		}
	}
}

func TestOwnerRefusalStopsAdmissionAndComputeAndRevokesReservations(t *testing.T) {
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
		if changed, err := s.Settle(ctx, a, paid.Chunk.Key, paid.Reservation(), session.Result{Paid: true}); err != nil || changed {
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
	var calls int
	if err := pool.QueryRow(ctx, "SELECT paid_calls FROM owner_usage WHERE uid='owner'").Scan(&calls); err != nil || calls != 1 {
		t.Fatalf("paid calls = %d, %v", calls, err)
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
