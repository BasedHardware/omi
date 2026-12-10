package oauthproviders_test

import (
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"net"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/oauthproviders"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
)

// serviceAccount is a service-account JSON key made for this test run. The key never
// leaves the test.
func serviceAccount(t *testing.T, keyID string) (string, *rsa.PublicKey) {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	doc, err := json.Marshal(map[string]string{
		"type": "service_account", "client_email": "signer@project-test.iam.gserviceaccount.com",
		"private_key_id": keyID, "private_key": string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})),
	})
	if err != nil {
		t.Fatal(err)
	}
	return string(doc), &key.PublicKey
}

func TestCustomTokenIsWhatFirebaseAdminSigns(t *testing.T) {
	t.Parallel()
	doc, public := serviceAccount(t, "key-id-test")
	signer, err := oauthproviders.NewSigner(doc, fixedClock())
	if err != nil {
		t.Fatal(err)
	}
	ctx, call := live(t)
	token, err := signer.Mint(ctx, call, "uid-test-\u00e9")
	if err != nil {
		t.Fatal(err)
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		t.Fatalf("token has %d parts", len(parts))
	}
	header, _ := base64.RawURLEncoding.DecodeString(parts[0])
	claims, _ := base64.RawURLEncoding.DecodeString(parts[1])
	// The bytes google.auth.jwt.encode writes for firebase_admin's create_custom_token:
	// Python's default separators, this key order, non-ASCII escaped.
	if string(header) != `{"alg": "RS256", "typ": "JWT", "kid": "key-id-test"}` {
		t.Errorf("header %s", header)
	}
	wantClaims := `{"iss": "signer@project-test.iam.gserviceaccount.com", "sub": "signer@project-test.iam.gserviceaccount.com", ` +
		`"aud": "https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit", ` +
		`"uid": "uid-test-` + "\\u00e9" + `", "iat": 1767323045, "exp": 1767326645}`
	if string(claims) != wantClaims {
		t.Errorf("claims %s\nwant   %s", claims, wantClaims)
	}
	signature, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil {
		t.Fatal(err)
	}
	digest := sha256.Sum256([]byte(parts[0] + "." + parts[1]))
	if err := rsa.VerifyPKCS1v15(public, crypto.SHA256, digest[:], signature); err != nil {
		t.Fatalf("the token does not verify with the service account's key: %v", err)
	}
	again, err := signer.Mint(ctx, call, "uid-test-\u00e9")
	if err != nil || again != token {
		t.Error("the same uid at the same instant gives a different token: RS256 is deterministic")
	}
}

func TestCustomTokenWithoutAKeyIDHasNoKid(t *testing.T) {
	t.Parallel()
	doc, _ := serviceAccount(t, "")
	signer, err := oauthproviders.NewSigner(doc, fixedClock())
	if err != nil {
		t.Fatal(err)
	}
	ctx, call := live(t)
	token, err := signer.Mint(ctx, call, "uid-test-1")
	if err != nil {
		t.Fatal(err)
	}
	header, _ := base64.RawURLEncoding.DecodeString(strings.Split(token, ".")[0])
	if string(header) != `{"alg": "RS256", "typ": "JWT"}` {
		t.Errorf("header %s", header)
	}
}

func TestMintRefusesAUIDFirebaseWouldRefuse(t *testing.T) {
	t.Parallel()
	doc, _ := serviceAccount(t, "k")
	signer, err := oauthproviders.NewSigner(doc, fixedClock())
	if err != nil {
		t.Fatal(err)
	}
	ctx, call := live(t)
	for name, uid := range map[string]string{"an empty uid": "", "a uid over 128 characters": strings.Repeat("u", 129)} {
		if _, err := signer.Mint(ctx, call, uid); !errors.Is(err, authsession.ErrIncomplete) {
			t.Errorf("%s: %v", name, err)
		}
	}
	if _, err := signer.Mint(ctx, call, strings.Repeat("u", 128)); err != nil {
		t.Errorf("a uid of exactly 128 characters: %v", err)
	}
}

func TestSignerNeedsAUsableServiceAccountKey(t *testing.T) {
	t.Parallel()
	good, _ := serviceAccount(t, "k")
	ecPEM, _ := ecKeyPEM(t)
	ecDoc, err := json.Marshal(map[string]string{"client_email": "signer@example.test", "private_key": ecPEM})
	if err != nil {
		t.Fatal(err)
	}
	bad := map[string]string{
		"text that is not JSON": "not json",
		"a key with no email":   `{"private_key": "x"}`,
		"a key that is not PEM": `{"client_email": "signer@example.test", "private_key": "x"}`,
		"a key that is not RSA": string(ecDoc),
		"an empty document":     `{}`,
	}
	for name, doc := range bad {
		if _, err := oauthproviders.NewSigner(doc, fixedClock()); err == nil {
			t.Errorf("%s: accepted", name)
		} else if strings.Contains(err.Error(), "BEGIN") {
			t.Errorf("%s: the error quotes key material", name)
		}
	}
	if _, err := oauthproviders.NewSigner(good, nil); err == nil {
		t.Error("a signer was built without a clock")
	}
}

func TestDeploymentWithoutASignerRefusesToMint(t *testing.T) {
	t.Parallel()
	ctx, call := live(t)
	if _, err := (oauthproviders.NoSigner{}).Mint(ctx, call, "uid-test-1"); !errors.Is(err, authsession.ErrNotConfigured) {
		t.Fatalf("err = %v, want ErrNotConfigured", err)
	}
}

func emulator(t *testing.T, s *stub) *oauthproviders.Emulator {
	t.Helper()
	e, err := oauthproviders.NewEmulator(strings.TrimPrefix(s.URL, "http://"), "project-test",
		(&net.Dialer{Timeout: time.Second}).DialContext, fixedClock())
	if err != nil {
		t.Fatal(err)
	}
	return e
}

const emulatorPath = "/identitytoolkit.googleapis.com/v1/projects/project-test"

func TestEmulatorCreatesAUserOnlyWhenLookupFindsNone(t *testing.T) {
	t.Parallel()
	t.Run("an existing user is left alone", func(t *testing.T) {
		t.Parallel()
		s := newStub(t, map[string]answer{emulatorPath + "/accounts:lookup": {status: 200, fixture: "emulator_lookup_found.json"}})
		ctx, call := live(t)
		if err := emulator(t, s).EnsureUser(ctx, call, "uid-test-dev", "uid-test-dev@local.test"); err != nil {
			t.Fatal(err)
		}
		if req := s.only(t); req.body != `{"localId":["uid-test-dev"]}` || req.authorization != "Bearer owner" {
			t.Errorf("lookup %+v", req)
		}
	})
	t.Run("a missing user is created verified", func(t *testing.T) {
		t.Parallel()
		s := newStub(t, map[string]answer{
			emulatorPath + "/accounts:lookup": {status: 200, fixture: "emulator_lookup_empty.json"},
			emulatorPath + "/accounts":        {status: 200, raw: `{"localId": "uid-test-dev"}`},
		})
		ctx, call := live(t)
		if err := emulator(t, s).EnsureUser(ctx, call, "uid-test-dev", "uid-test-dev@local.test"); err != nil {
			t.Fatal(err)
		}
		s.mu.Lock()
		defer s.mu.Unlock()
		if len(s.requests) != 2 || s.requests[1].body != `{"localId":"uid-test-dev","email":"uid-test-dev@local.test","emailVerified":true}` {
			t.Errorf("requests %+v", s.requests)
		}
	})
	t.Run("a create the emulator refuses is an error", func(t *testing.T) {
		t.Parallel()
		s := newStub(t, map[string]answer{
			emulatorPath + "/accounts:lookup": {status: 400, raw: `{}`},
			emulatorPath + "/accounts":        {status: 400, raw: `{}`},
		})
		ctx, call := live(t)
		if err := emulator(t, s).EnsureUser(ctx, call, "uid-test-dev", "x@local.test"); !errors.Is(err, authsession.ErrRefused) {
			t.Fatalf("err = %v", err)
		}
	})
}

func TestEmulatorTokenIsUnsigned(t *testing.T) {
	t.Parallel()
	s := newStub(t, nil)
	ctx, call := live(t)
	token, err := emulator(t, s).Mint(ctx, call, "uid-test-dev")
	if err != nil {
		t.Fatal(err)
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 || parts[2] != "" {
		t.Fatalf("token %q: want header, claims and an empty signature", token)
	}
	header, _ := base64.RawURLEncoding.DecodeString(parts[0])
	claims, _ := base64.RawURLEncoding.DecodeString(parts[1])
	if string(header) != `{"alg": "none", "typ": "JWT"}` || !strings.Contains(string(claims), `"iss": "firebase-auth-emulator@example.com"`) ||
		!strings.Contains(string(claims), `"uid": "uid-test-dev"`) {
		t.Errorf("header %s claims %s", header, claims)
	}
}

func TestEmulatorNeedsAHostAProjectAndADialer(t *testing.T) {
	t.Parallel()
	dial := (&net.Dialer{}).DialContext
	if _, err := oauthproviders.NewEmulator("", "p", dial, fixedClock()); err == nil {
		t.Error("no host accepted")
	}
	if _, err := oauthproviders.NewEmulator("localhost:9099/x", "p", dial, fixedClock()); err == nil {
		t.Error("a host with a path accepted")
	}
	if _, err := oauthproviders.NewEmulator("localhost:9099", "p", nil, fixedClock()); err == nil {
		t.Error("no dialer accepted")
	}
}
