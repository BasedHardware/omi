package authsessionstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestSessionIsWrittenInPythonsShapeWithItsLifetime(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	id := redistest.Unique(t, "sid")
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.StartSession(ctx, call, id, session, ttl(t, rules.SessionSeconds)); err != nil {
		t.Fatal(err)
	}
	raw, ok, err := client.Get(ctx, "auth_session:"+id)
	if err != nil || !ok {
		t.Fatalf("no record under Python's key: %v", err)
	}
	var fields map[string]any
	if err := json.Unmarshal([]byte(raw), &fields); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{
		"provider": "google", "redirect_uri": appURI, "state": nil, "flow_type": "user_auth",
		"code_challenge": challenge, "code_challenge_method": "S256", "auth_flow_id": "flow-test",
		"created_at": 1767323045.5, "referral_code": nil,
	}
	if len(fields) != len(want) {
		t.Fatalf("fields %v, want exactly Python's nine", fields)
	}
	for k, v := range want {
		if got, present := fields[k]; !present || got != v {
			t.Errorf("%s = %v (present %v), want %v", k, got, present, v)
		}
	}
	left, err := client.Do(ctx, "TTL", "auth_session:"+id)
	if err != nil || left.Int <= 0 || left.Int > rules.SessionSeconds {
		t.Fatalf("TTL = %d (%v), want 1..%d", left.Int, err, rules.SessionSeconds)
	}
}

func TestSessionIsTakenExactlyOnce(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	id := redistest.Unique(t, "sid")
	session, err := authsession.NewSession(binding(t, rules.ProviderApple), "client-state", true)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.StartSession(ctx, call, id, session, ttl(t, 60)); err != nil {
		t.Fatal(err)
	}
	got, err := store.TakeSession(ctx, call, id)
	if err != nil {
		t.Fatal(err)
	}
	state, stated := got.State()
	if got.Binding() != session.Binding() || state != "client-state" || !stated {
		t.Fatalf("taken session differs: %+v %q %v", got.Binding(), state, stated)
	}
	if _, ok, _ := client.Get(ctx, "auth_session:"+id); ok {
		t.Fatal("the session is still in Redis after it was taken")
	}
	if _, err := store.TakeSession(ctx, call, id); !errors.Is(err, authsession.ErrAbsent) {
		t.Fatalf("second take: %v, want ErrAbsent", err)
	}
}

func TestRecordsPythonWroteAreReadable(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	id := redistest.Unique(t, "py")
	// The bytes json.dumps produces for the dictionaries at routers/auth.py:397 and :202.
	pySession := `{"provider": "google", "redirect_uri": "omi://auth/callback", "state": null, "flow_type": "user_auth", ` +
		`"code_challenge": "` + challenge + `", "code_challenge_method": "S256", "auth_flow_id": "missing", ` +
		`"created_at": 1767323045.123456, "referral_code": null}`
	pyGrant := `{"credentials": "{\"provider\": \"apple\", \"id_token\": \"id-token-synthetic\", \"access_token\": null, ` +
		`\"provider_id\": \"apple.com\", \"full_name\": \"Ada Lovelace\"}", "redirect_uri": "omi://auth/callback", ` +
		`"code_challenge": "` + challenge + `", "code_challenge_method": "S256", "provider": "apple", ` +
		`"auth_flow_id": "missing", "created_at": 1767323045.123456, "referral_code": null}`
	for key, value := range map[string]string{"auth_session:" + id: pySession, "auth_code:" + id: pyGrant} {
		if _, err := client.Do(ctx, "SET", key, value, "EX", "300"); err != nil {
			t.Fatal(err)
		}
	}
	session, err := store.TakeSession(ctx, call, id)
	if err != nil {
		t.Fatalf("Python's session: %v", err)
	}
	if _, stated := session.State(); stated || session.Binding().Provider != rules.ProviderGoogle {
		t.Errorf("Python's session read wrongly: %+v", session.Binding())
	}
	grant, err := store.RedeemGrant(ctx, call, id)
	if err != nil {
		t.Fatalf("Python's grant: %v", err)
	}
	credentials, refusal := grant.Redeem(appURI, verifier)
	if refusal != nil || credentials.IDToken != "id-token-synthetic" || credentials.AccessToken != "" || credentials.FullName != "Ada Lovelace" {
		t.Errorf("Python's grant read wrongly: %+v %v", credentials, refusal)
	}
}

func TestGrantIsWrittenInPythonsShapeAndRedeemedExactlyOnce(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	code := redistest.Unique(t, "code")
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	grant, err := session.Grant(authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "id-token-synthetic", AccessToken: "access-token-synthetic"})
	if err != nil {
		t.Fatal(err)
	}
	if err := store.IssueGrant(ctx, call, code, grant, ttl(t, rules.GrantSeconds)); err != nil {
		t.Fatal(err)
	}
	raw, _, err := client.Get(ctx, "auth_code:"+code)
	if err != nil {
		t.Fatal(err)
	}
	var fields map[string]any
	if err := json.Unmarshal([]byte(raw), &fields); err != nil {
		t.Fatal(err)
	}
	inner, isString := fields["credentials"].(string)
	var credentials map[string]any
	if !isString || json.Unmarshal([]byte(inner), &credentials) != nil {
		t.Fatalf("credentials is not a JSON document in a string: %v", fields["credentials"])
	}
	if credentials["provider_id"] != "google.com" || credentials["id_token"] != "id-token-synthetic" || len(fields) != 8 {
		t.Errorf("grant fields %v, credentials %v", fields, credentials)
	}
	left, err := client.Do(ctx, "TTL", "auth_code:"+code)
	if err != nil || left.Int <= 0 || left.Int > rules.GrantSeconds {
		t.Fatalf("TTL = %d (%v)", left.Int, err)
	}
	if _, err := store.RedeemGrant(ctx, call, code); err != nil {
		t.Fatal(err)
	}
	if _, err := store.RedeemGrant(ctx, call, code); !errors.Is(err, authsession.ErrAbsent) {
		t.Fatalf("second redeem: %v, want ErrAbsent", err)
	}
}

func TestCorruptRecordIsRefusedAndStillRemoved(t *testing.T) {
	t.Parallel()
	good := `"code_challenge": "` + challenge + `", "code_challenge_method": "S256"`
	cases := map[string]string{
		"a value that is not JSON":                  `not json`,
		"a provider that is not google or apple":    `{"provider": "other", "redirect_uri": "omi://auth/callback", ` + good + `}`,
		"a redirect URI outside the allow-list":     `{"provider": "google", "redirect_uri": "example-unlisted://auth/callback", ` + good + `}`,
		"an http redirect URI that is not loopback": `{"provider": "google", "redirect_uri": "http://example.test/cb", ` + good + `}`,
		"no challenge":             `{"provider": "google", "redirect_uri": "omi://auth/callback", "code_challenge_method": "S256"}`,
		"a method other than S256": `{"provider": "google", "redirect_uri": "omi://auth/callback", "code_challenge": "` + challenge + `", "code_challenge_method": "plain"}`,
	}
	for name, value := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			store, client := openStore(t)
			ctx, call := live(t)
			id := redistest.Unique(t, "bad")
			for _, key := range []string{"auth_session:" + id, "auth_code:" + id} {
				if _, err := client.Do(ctx, "SET", key, value, "EX", "300"); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := store.TakeSession(ctx, call, id); !errors.Is(err, authsession.ErrCorrupt) {
				t.Errorf("session: %v, want ErrCorrupt", err)
			}
			if _, err := store.RedeemGrant(ctx, call, id); !errors.Is(err, authsession.ErrCorrupt) {
				t.Errorf("grant: %v, want ErrCorrupt", err)
			}
			for _, key := range []string{"auth_session:" + id, "auth_code:" + id} {
				if _, ok, _ := client.Get(ctx, key); ok {
					t.Errorf("%s survived being taken", key)
				}
			}
		})
	}
}

func TestGrantWithoutBoundCredentialsIsNotAGrant(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	code := redistest.Unique(t, "legacy")
	// The shape Python wrote before codes were bound to a redirect URI: the credentials at
	// the top level, no redirect_uri and no challenge.
	legacy := `{"provider": "google", "id_token": "id-token-synthetic", "access_token": "a", "provider_id": "google.com"}`
	if _, err := client.Do(ctx, "SET", "auth_code:"+code, legacy, "EX", "300"); err != nil {
		t.Fatal(err)
	}
	if _, err := store.RedeemGrant(ctx, call, code); !errors.Is(err, authsession.ErrCorrupt) {
		t.Fatalf("legacy grant: %v, want ErrCorrupt", err)
	}
}

func TestRecordCannotBeWrittenWithoutALifetime(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	id := redistest.Unique(t, "nottl")
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.StartSession(ctx, call, id, session, rules.TTL{}); err == nil {
		t.Fatal("a session was written with the zero lifetime")
	}
	if _, ok, _ := client.Get(ctx, "auth_session:"+id); ok {
		t.Fatal("a record exists without a lifetime")
	}
}

func TestExpiredRecordIsAbsentAndOneNotYetExpiredIsTaken(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	lastSecond := redistest.Unique(t, "edge")
	if err := store.StartSession(ctx, call, lastSecond, session, ttl(t, 1)); err != nil {
		t.Fatal(err)
	}
	if _, err := store.TakeSession(ctx, call, lastSecond); err != nil {
		t.Fatalf("a record inside its last second: %v", err)
	}
	gone := redistest.Unique(t, "gone")
	if err := store.StartSession(ctx, call, gone, session, ttl(t, 60)); err != nil {
		t.Fatal(err)
	}
	// Redis owns expiry: move this record's deadline to one millisecond and wait for Redis
	// to say the key no longer exists.
	if _, err := client.Do(ctx, "PEXPIRE", "auth_session:"+gone, "1"); err != nil {
		t.Fatal(err)
	}
	for range 100_000 {
		exists, err := client.Do(ctx, "EXISTS", "auth_session:"+gone)
		if err != nil {
			t.Fatal(err)
		}
		if exists.Int == 0 {
			break
		}
	}
	if _, err := store.TakeSession(ctx, call, gone); !errors.Is(err, authsession.ErrAbsent) {
		t.Fatalf("an expired record: %v, want ErrAbsent", err)
	}
}

func TestRedisDownIsUnavailableOnEveryCall(t *testing.T) {
	t.Parallel()
	store := deadStore(t)
	ctx, call := live(t)
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	grant, err := session.Grant(authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: "id-token-synthetic"})
	if err != nil {
		t.Fatal(err)
	}
	_, takeErr := store.TakeSession(ctx, call, "sid")
	_, redeemErr := store.RedeemGrant(ctx, call, "code")
	for name, err := range map[string]error{
		"StartSession": store.StartSession(ctx, call, "sid", session, ttl(t, 300)),
		"TakeSession":  takeErr,
		"IssueGrant":   store.IssueGrant(ctx, call, "code", grant, ttl(t, 300)),
		"RedeemGrant":  redeemErr,
	} {
		if !errors.Is(err, authsession.ErrUnavailable) {
			t.Errorf("%s: %v, want ErrUnavailable", name, err)
		}
	}
}

func TestEndedCallDoesNoRedisWork(t *testing.T) {
	t.Parallel()
	store, client := openStore(t)
	ctx, call := live(t)
	id := redistest.Unique(t, "ended")
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.StartSession(ctx, call, id, session, ttl(t, 60)); err != nil {
		t.Fatal(err)
	}
	// A test's Call ends when the test does, which is when its cleanups run. A take made
	// then must refuse without touching the record.
	t.Cleanup(func() {
		if call.Err() == nil {
			t.Error("the call is still live in cleanup")
		}
		if _, err := store.TakeSession(context.Background(), call, id); !errors.Is(err, context.Canceled) {
			t.Errorf("take on an ended call: %v", err)
		}
		if _, ok, err := client.Get(context.Background(), "auth_session:"+id); err != nil || !ok {
			t.Errorf("the record was taken by an ended call (found %v, err %v)", ok, err)
		}
	})
}

func TestStoreWithoutRedisIsUnavailable(t *testing.T) {
	t.Parallel()
	store, err := authsessionstore.New(nil, rules.DefaultSchemes())
	if err != nil {
		t.Fatal(err)
	}
	ctx, call := live(t)
	if _, err := store.TakeSession(ctx, call, "sid"); !errors.Is(err, authsession.ErrUnavailable) {
		t.Errorf("take: %v", err)
	}
	if _, err := store.RedeemGrant(ctx, call, "code"); !errors.Is(err, authsession.ErrUnavailable) {
		t.Errorf("redeem: %v", err)
	}
	session, err := authsession.NewSession(binding(t, rules.ProviderGoogle), "", false)
	if err != nil {
		t.Fatal(err)
	}
	if err := store.StartSession(ctx, call, "sid", session, ttl(t, 60)); !errors.Is(err, authsession.ErrUnavailable) {
		t.Errorf("start: %v", err)
	}
}

func TestStoreNeedsAnAllowList(t *testing.T) {
	t.Parallel()
	_, client := openStore(t)
	if _, err := authsessionstore.New(client, rules.Schemes{}); err == nil {
		t.Error("a store was built without an allow-list")
	}
}

func TestIDsAreDistinctUUIDv4(t *testing.T) {
	t.Parallel()
	shape := regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)
	seen := map[string]bool{}
	for range 1000 {
		id, err := authsessionstore.IDs{}.New()
		if err != nil {
			t.Fatal(err)
		}
		if !shape.MatchString(id) || seen[id] {
			t.Fatalf("id %q is malformed or repeated", id)
		}
		seen[id] = true
	}
}
