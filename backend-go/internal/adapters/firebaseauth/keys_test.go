package firebaseauth

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"sync"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"
)

func verifyAt(t *testing.T, v *Verifier, clk *fakeClock, key *rsa.PrivateKey, kid string) error {
	t.Helper()
	_, err := v.Verify(t.Context(), token(t, key, kid, validClaims(clk.Now(), "uid")))
	return err
}

func wantHits(t *testing.T, srv *jwksServer, want int64) {
	t.Helper()
	if got := srv.hits.Load(); got != want {
		t.Fatalf("JWKS fetches: got %d, want %d", got, want)
	}
}

func wantUnavailable(t *testing.T, err error) {
	t.Helper()
	if !errors.Is(err, ErrKeysUnavailable) {
		t.Fatalf("got %v, want ErrKeysUnavailable", err)
	}
	if EdgeOutcomeOf(err) != EdgeUnavailable {
		t.Fatalf("an unavailable verdict must classify as edge_unavailable")
	}
}

func TestKeysCachedForMaxAge(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	srv.set(func() { srv.cacheControl = "public, max-age=7200, must-revalidate, no-transform"; srv.age = "3600" })
	v := newVerifier(t, srv.config(clk))
	for range 5 {
		if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
			t.Fatal(err)
		}
	}
	wantHits(t, srv, 1)
	clk.advance(59 * time.Minute)
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatal(err)
	}
	wantHits(t, srv, 1)
	// max-age 7200 less Age 3600: stale after one hour.
	clk.advance(2 * time.Minute)
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatal(err)
	}
	wantHits(t, srv, 2)
}

func TestCacheTTLClampsAndDefaults(t *testing.T) {
	t.Parallel()
	cases := []struct {
		cacheControl, age string
		want              time.Duration
	}{
		{"", "", time.Hour},
		{"public, must-revalidate", "", time.Hour},
		{"max-age=abc", "", time.Hour},
		{"max-age=-5", "", time.Hour},
		{"max-age=10", "", time.Minute},
		{"max-age=999999", "", 24 * time.Hour},
		{"MAX-AGE=120", "", 2 * time.Minute},
		{`no-cache, max-age="300"`, "", 5 * time.Minute},
		{"max-age=19213", "13", 19200 * time.Second},
		{"max-age=600", "900", time.Minute},
		{"max-age=600", "junk", 10 * time.Minute},
		{"s-maxage=5, max-age=900", "", 15 * time.Minute},
	}
	for _, tc := range cases {
		h := http.Header{}
		h.Set("Cache-Control", tc.cacheControl)
		h.Set("Age", tc.age)
		if got := cacheTTL(h); got != tc.want {
			t.Fatalf("Cache-Control %q Age %q: got %v, want %v", tc.cacheControl, tc.age, got, tc.want)
		}
	}
}

func TestRotatedKidForcesOneRefresh(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatal(err)
	}
	srv.setKeys(t, map[string]*rsa.PrivateKey{"a": keyA(), "b": keyB()})
	if err := verifyAt(t, v, clk, keyB(), "b"); err != nil {
		t.Fatalf("a rotated kid must be fetched: %v", err)
	}
	wantHits(t, srv, 2)
	for range 3 {
		if err := verifyAt(t, v, clk, keyB(), "b"); err != nil {
			t.Fatal(err)
		}
	}
	wantHits(t, srv, 2)
}

func TestUnknownKidCooldown(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatal(err)
	}
	wantReason(t, verifyAt(t, v, clk, keyB(), "invented-1"), ReasonKeyUnknown)
	wantHits(t, srv, 2)
	// Within the cooldown, more invented kids are refused without a fetch.
	for i := range 10 {
		wantReason(t, verifyAt(t, v, clk, keyB(), fmt.Sprintf("invented-%d", i+2)), ReasonKeyUnknown)
	}
	wantHits(t, srv, 2)
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatalf("a known kid is unaffected by the cooldown: %v", err)
	}
	clk.advance(defaultUnknownKeyCooldown + time.Second)
	wantReason(t, verifyAt(t, v, clk, keyB(), "invented-99"), ReasonKeyUnknown)
	wantHits(t, srv, 3)
}

func TestJWKSFailureFailsClosed(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	srv.set(func() { srv.status = http.StatusInternalServerError })
	v := newVerifier(t, srv.config(clk))
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
	wantHits(t, srv, 1)
	// Within the failure backoff nothing is fetched.
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
	wantHits(t, srv, 1)

	clk.advance(defaultFailureBackoff + time.Second)
	srv.set(func() { srv.status = http.StatusOK })
	if err := verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatalf("recovered endpoint: %v", err)
	}
	wantHits(t, srv, 2)

	// Keys that expire while the endpoint is down are not used.
	srv.set(func() { srv.status = http.StatusServiceUnavailable })
	clk.advance(2 * time.Hour)
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
	wantHits(t, srv, 3)

	// A body that is not a JWKS, or one with no usable key, also fails closed.
	clk.advance(time.Minute)
	srv.set(func() { srv.status = http.StatusOK; srv.body = []byte(`<html>oops</html>`) })
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
	clk.advance(time.Minute)
	srv.set(func() { srv.body = []byte(`{"keys":[]}`) })
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
	wantHits(t, srv, 5)
}

func TestJWKSTimeoutFailsClosed(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	block := make(chan struct{})
	t.Cleanup(func() { close(block) })
	srv.set(func() { srv.block = block })
	cfg := srv.config(clk)
	cfg.HTTPClient.Timeout = 100 * time.Millisecond
	v := newVerifier(t, cfg)
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
}

func TestCallerCancelDoesNotCancelSharedFetch(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	block := make(chan struct{})
	srv.set(func() { srv.block = block })
	v := newVerifier(t, srv.config(clk))
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	_, err := v.Verify(ctx, token(t, keyA(), "a", validClaims(clk.Now(), "uid")))
	if !errors.Is(err, context.Canceled) || EdgeOutcomeOf(err) != EdgeUnavailable {
		t.Fatalf("a cancelled caller gets its context error, classified unavailable; got %v", err)
	}
	srv.set(func() { srv.block = nil })
	close(block)
	if err = verifyAt(t, v, clk, keyA(), "a"); err != nil {
		t.Fatal(err)
	}
	wantHits(t, srv, 1)
}

func TestOversizedJWKSRejected(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA(), "b": keyB()})
	cfg := srv.config(clk)
	cfg.MaxKeysBytes = 512
	v := newVerifier(t, cfg)
	wantUnavailable(t, verifyAt(t, v, clk, keyA(), "a"))
}

func TestParseKeysSkipsUnusable(t *testing.T) {
	t.Parallel()
	weak, err := rsa.GenerateKey(rand.Reader, 1024)
	if err != nil {
		t.Fatal(err)
	}
	ec, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	jwk := func(key any, kid, alg, use string) json.RawMessage {
		data, marshalErr := json.Marshal(jose.JSONWebKey{Key: key, KeyID: kid, Algorithm: alg, Use: use})
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		return data
	}
	set := func(keys ...json.RawMessage) []byte {
		data, marshalErr := json.Marshal(map[string]any{"keys": keys})
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		return data
	}
	keys, err := parseKeys(set(
		jwk(&keyA().PublicKey, "", "RS256", "sig"),
		jwk(&keyA().PublicKey, "enc", "RS256", "enc"),
		jwk(&keyA().PublicKey, "rs384", "RS384", "sig"),
		jwk(&weak.PublicKey, "weak", "RS256", "sig"),
		jwk(&ec.PublicKey, "ec", "ES256", "sig"),
		json.RawMessage(`{"kty":"RSA","kid":"broken","n":"!!","e":"AQAB"}`),
		jwk(&keyA().PublicKey, "good", "", ""),
		jwk(&keyB().PublicKey, "good", "RS256", "sig"),
	))
	if err != nil {
		t.Fatal(err)
	}
	if len(keys) != 1 || keys["good"] == nil {
		t.Fatalf("only the usable key is kept; got %d keys", len(keys))
	}
	if pub, ok := keys["good"].(*rsa.PublicKey); !ok || !pub.Equal(&keyA().PublicKey) {
		t.Fatal("a duplicate kid keeps the first key")
	}
	if _, err = parseKeys(set(jwk(&weak.PublicKey, "weak", "RS256", "sig"))); err == nil {
		t.Fatal("a set with no usable key must be refused")
	}
	if _, err = parseKeys([]byte(`not json`)); err == nil {
		t.Fatal("a body that is not JSON must be refused")
	}
}

func TestConcurrentVerifyCoalescesFetches(t *testing.T) {
	t.Parallel()
	clk := newFakeClock()
	srv := newJWKSServer(t, map[string]*rsa.PrivateKey{"a": keyA()})
	v := newVerifier(t, srv.config(clk))
	good := token(t, keyA(), "a", validClaims(clk.Now(), "uid"))
	invented := make([]string, 64)
	for i := range invented {
		invented[i] = token(t, keyB(), fmt.Sprintf("invented-%d", i), validClaims(clk.Now(), "uid"))
	}
	run := func(tokens func(i int) string, check func(error) bool) {
		var wg sync.WaitGroup
		failures := make(chan error, 64)
		for i := range 64 {
			wg.Go(func() {
				if _, err := v.Verify(t.Context(), tokens(i)); !check(err) {
					failures <- err
				}
			})
		}
		wg.Wait()
		close(failures)
		for err := range failures {
			t.Fatalf("unexpected verdict: %v", err)
		}
	}
	accepted := func(err error) bool { return err == nil }
	run(func(int) string { return good }, accepted)
	wantHits(t, srv, 1)

	// Expiry under load: one refresh, not 64.
	clk.advance(2 * time.Hour)
	good = token(t, keyA(), "a", validClaims(clk.Now(), "uid"))
	run(func(int) string { return good }, accepted)
	wantHits(t, srv, 2)

	// 64 invented kids at once force at most one refresh.
	run(func(i int) string { return invented[i] }, func(err error) bool {
		rej, ok := errors.AsType[*RejectedError](err)
		return ok && rej.Reason == ReasonKeyUnknown
	})
	wantHits(t, srv, 3)
}

type jwksCloseFailure struct {
	*bytes.Reader
	closed bool
}

func (b *jwksCloseFailure) Close() error {
	b.closed = true
	return errors.New("late close failure")
}

func (b *jwksCloseFailure) RoundTrip(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Body: b}, nil
}

func TestFetchAcceptsCompleteKeysDespiteCloseFailure(t *testing.T) {
	t.Parallel()
	var set jwksServer
	set.setKeys(t, map[string]*rsa.PrivateKey{"good": keyA()})
	body := &jwksCloseFailure{Reader: bytes.NewReader(set.body)}
	cache := keyCache{url: "https://keys.test", http: &http.Client{Transport: body}, maxBytes: int64(len(set.body))}
	keys, _, err := cache.fetch(t.Context())
	if err != nil || keys["good"] == nil || !body.closed {
		t.Fatalf("keys=%d closed=%v err=%v", len(keys), body.closed, err)
	}
}
