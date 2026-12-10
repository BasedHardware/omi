package firebaseauth

import (
	"crypto"
	"crypto/hmac"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"
)

const testProject = "omi-test-project"

// Keys are generated once per test binary; nothing secret is committed.
var (
	keyA = sync.OnceValue(func() *rsa.PrivateKey { return mustKey(2048) })
	keyB = sync.OnceValue(func() *rsa.PrivateKey { return mustKey(2048) })
)

func mustKey(bits int) *rsa.PrivateKey {
	k, err := rsa.GenerateKey(rand.Reader, bits)
	if err != nil {
		panic(err)
	}
	return k
}

// fakeClock is a settable clock. After fires at once so nothing sleeps.
type fakeClock struct {
	mu sync.Mutex
	t  time.Time
}

func newFakeClock() *fakeClock {
	return &fakeClock{t: time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)}
}

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.t
}

func (c *fakeClock) After(time.Duration) <-chan time.Time {
	ch := make(chan time.Time, 1)
	ch <- c.Now()
	return ch
}

func (c *fakeClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.t = c.t.Add(d)
}

// jwksServer serves a settable JWKS over TLS and counts requests.
type jwksServer struct {
	srv  *httptest.Server
	hits atomic.Int64

	mu           sync.Mutex
	body         []byte
	status       int
	cacheControl string
	age          string
	block        chan struct{}
}

func newJWKSServer(t *testing.T, keys map[string]*rsa.PrivateKey) *jwksServer {
	t.Helper()
	s := &jwksServer{status: http.StatusOK, cacheControl: "public, max-age=3600, must-revalidate"}
	s.setKeys(t, keys)
	s.srv = httptest.NewTLSServer(http.HandlerFunc(s.serve))
	t.Cleanup(s.srv.Close)
	return s
}

func (s *jwksServer) serve(w http.ResponseWriter, r *http.Request) {
	s.hits.Add(1)
	s.mu.Lock()
	body, status, cc, age, block := s.body, s.status, s.cacheControl, s.age, s.block
	s.mu.Unlock()
	if block != nil {
		select {
		case <-block:
		case <-r.Context().Done():
			return
		}
	}
	if cc != "" {
		w.Header().Set("Cache-Control", cc)
	}
	if age != "" {
		w.Header().Set("Age", age)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if _, err := w.Write(body); err != nil {
		return
	}
}

func (s *jwksServer) setKeys(t *testing.T, keys map[string]*rsa.PrivateKey) {
	t.Helper()
	set := jose.JSONWebKeySet{}
	for kid, k := range keys {
		set.Keys = append(set.Keys, jose.JSONWebKey{Key: &k.PublicKey, KeyID: kid, Algorithm: "RS256", Use: "sig"})
	}
	body, err := json.Marshal(set)
	if err != nil {
		t.Fatal(err)
	}
	s.set(func() { s.body = body })
}

func (s *jwksServer) set(f func()) {
	s.mu.Lock()
	defer s.mu.Unlock()
	f()
}

func (s *jwksServer) config(clk *fakeClock) Config {
	client := s.srv.Client()
	client.Timeout = 5 * time.Second
	return Config{ProjectID: testProject, KeysURL: s.srv.URL + "/jwks", HTTPClient: client, Clock: clk}
}

func newVerifier(t *testing.T, cfg Config) *Verifier {
	t.Helper()
	v, err := New(cfg)
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	return v
}

// validClaims are the claims of a fresh ID token for uid at now.
func validClaims(now time.Time, uid string) map[string]any {
	return map[string]any{
		"iss":       issuerPrefix + testProject,
		"aud":       testProject,
		"sub":       uid,
		"user_id":   uid,
		"iat":       now.Add(-time.Minute).Unix(),
		"exp":       now.Add(59 * time.Minute).Unix(),
		"auth_time": now.Add(-time.Hour).Unix(),
	}
}

func rsHeader(kid string) map[string]any {
	return map[string]any{"alg": "RS256", "kid": kid, "typ": "JWT"}
}

func b64json(t *testing.T, v any) string {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return base64.RawURLEncoding.EncodeToString(data)
}

// signRS signs header.claims with key using hash, as RS256 (SHA-256) or RS384 (SHA-384).
func signRS(t *testing.T, key *rsa.PrivateKey, hash crypto.Hash, head, body map[string]any) string {
	t.Helper()
	input := b64json(t, head) + "." + b64json(t, body)
	h := hash.New()
	h.Write([]byte(input))
	sig, err := rsa.SignPKCS1v15(nil, key, hash, h.Sum(nil))
	if err != nil {
		t.Fatal(err)
	}
	return input + "." + base64.RawURLEncoding.EncodeToString(sig)
}

func token(t *testing.T, key *rsa.PrivateKey, kid string, body map[string]any) string {
	t.Helper()
	return signRS(t, key, crypto.SHA256, rsHeader(kid), body)
}

func signHS(t *testing.T, secret []byte, head, body map[string]any) string {
	t.Helper()
	input := b64json(t, head) + "." + b64json(t, body)
	mac := hmac.New(sha256.New, secret)
	mac.Write([]byte(input))
	return input + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func wantReason(t *testing.T, err error, want Reason) {
	t.Helper()
	rej, ok := errors.AsType[*RejectedError](err)
	if !ok {
		t.Fatalf("got error %v, want rejection %s", err, want)
	}
	if rej.Reason != want {
		t.Fatalf("got reason %s, want %s", rej.Reason, want)
	}
}
