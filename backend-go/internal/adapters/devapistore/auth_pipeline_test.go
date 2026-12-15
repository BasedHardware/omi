package devapistore

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// markerGate is apix's deletion gate over the emulator's account_deletions marker.
type markerGate struct{ store *docstore.Store }

func (g markerGate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	m, err := g.store.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: m != nil, Status: m["wipe_status"]}, err
}

// serve sends one Developer API GET through the apix shell with the bench's key.
func (b *authBench) serve(t *testing.T) *httptest.ResponseRecorder {
	t.Helper()
	return b.serveWith(t, "Bearer "+b.token)
}

// serveWith sends one Developer API GET through the apix shell: the authenticator under
// test, then the deletion gate on the emulator. The route answers the admitted identity,
// as the generator's FastAPI probe does.
func (b *authBench) serveWith(t *testing.T, authorization string) *httptest.ResponseRecorder {
	t.Helper()
	unit := apix.Unit{Name: "devauth", Reasons: []apix.Reason{"devauth_probe"}, Routes: []apix.Route{{
		Method: http.MethodGet, Pattern: "/v1/dev/user/goals",
		Policy: apix.Policy{
			Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthDevAPIKey}, Deletion: apix.GateEnforced,
			Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone,
			Surface: apix.SurfaceDeveloperAPI, DataDomain: apix.DomainCredentials,
		},
		Handle: func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
			p := call.Principal()
			return apix.Output{Body: map[string]any{
				"uid": call.Tenant(), "scopes": p.Scopes, "key_id": p.RateKey[strings.LastIndexByte(p.RateKey, ':')+1:],
			}}, nil
		},
	}}}
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = b.auth
	kit := apitest.Open(t, unit, apitest.Deps{Auth: auth, Gate: markerGate{b.store.Store}, Limiter: apitest.Unlimited{}})
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/dev/user/goals", nil)
	r.Header.Set("Authorization", authorization)
	rec := httptest.NewRecorder()
	kit.Handler().ServeHTTP(rec, r)
	return rec
}

func expectResponse(t *testing.T, got *httptest.ResponseRecorder, status int, body string) {
	t.Helper()
	if got.Code != status || !sameJSON(got.Body.Bytes(), []byte(body)) {
		t.Fatalf("got %d %s, want %d %s", got.Code, got.Body, status, body)
	}
}

// D2. Python stamps the key of an owner being deleted and then answers 403 from its
// deletion fence (dev_api_key.py:313-324, endpoints.py:121-134). Go writes nothing for that
// owner and lets apix's gate give the same 403, never 401.
func TestDeletingOwnerOnACacheMissGetsPythonsForbidden(t *testing.T) {
	t.Parallel()
	b := openAuth(t)
	b.seed(t, false, nil)
	ctx := t.Context()
	if _, err := b.store.Raw.Doc("account_deletions/uid-test-owner").Set(ctx, map[string]any{"wipe_status": "pending"}); err != nil {
		t.Fatal(err)
	}
	expectResponse(t, b.serve(t), 403,
		`{"detail":{"code":"account_deletion_in_progress","status":"pending","retryable":false}}`)
	snap, err := b.store.Raw.Doc("dev_api_keys/key-1").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for _, field := range []string{"last_used_at", "app_id", "scopes", "id"} {
		if _, ok := snap.Data()[field]; ok {
			t.Fatalf("wrote %s while deleting", field)
		}
	}
	// The next request is a cache hit and still meets the gate.
	expectResponse(t, b.serve(t), 403,
		`{"detail":{"code":"account_deletion_in_progress","status":"pending","retryable":false}}`)
}

// D4. Python's key check handles no Firestore or Redis exception in the lookup, the fill or
// the stamp, so FastAPI answers 500 text/plain "Internal Server Error". The stamp's NotFound
// is the one handled case (401).
func TestStoreFailureInTheKeyCheckAnswersPythonsUnhandled500(t *testing.T) {
	t.Parallel()
	failure := errors.New("rpc error: code = Unavailable")
	for _, c := range []struct {
		name  string
		fault func(b *authBench)
	}{
		{"firestore lookup", func(b *authBench) {
			b.auth.scan = func(context.Context, string) ([]docstore.ScanRow, error) { return nil, failure }
		}},
		{"stamp", func(b *authBench) {
			b.auth.touch = func(context.Context, string, string, time.Time) error { return failure }
		}},
		{"redis fill", func(b *authBench) {
			b.probe.fault = func(args []string) bool { return args[0] == "EVAL" }
		}},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, false, nil)
			c.fault(b)
			got := b.serve(t)
			if got.Code != 500 || got.Body.String() != "Internal Server Error" ||
				got.Header().Get("Content-Type") != "text/plain; charset=utf-8" {
				t.Fatalf("got %d %v %q", got.Code, got.Header(), got.Body)
			}
		})
	}
}

// D7. A uid that is not a document id is not refused by the key check. Python's deletion
// fence cannot read its marker and answers 503 account_deletion_state_unavailable
// (endpoints.py:103-118); apix's gate gives the same answer, on a miss and on the hit after.
// Go writes nothing for an owner no fence can guard.
func TestUIDThatIsNotADocumentIDAnswersPythons503(t *testing.T) {
	t.Parallel()
	b := openAuth(t)
	if _, err := b.store.Raw.Doc("dev_api_keys/key-1").Set(t.Context(), map[string]any{
		"user_id": "uid-test/owner", "hashed_key": b.hash, "name": "fixture",
	}); err != nil {
		t.Fatal(err)
	}
	const body = `{"detail":{"code":"account_deletion_state_unavailable","retryable":true}}`
	expectResponse(t, b.serve(t), 503, body)
	expectResponse(t, b.serve(t), 503, body)
	snap, err := b.store.Raw.Doc("dev_api_keys/key-1").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := snap.Data()["last_used_at"]; ok {
		t.Fatal("stamped a key whose owner has no readable deletion fence")
	}
}
