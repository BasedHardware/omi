package rules

import (
	"strings"
	"testing"
	"time"
)

var keyedNow = time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC)

func pendingClaim() Claim {
	return Claim{
		State: ClaimPending, Environment: "prod", StartedAt: keyedNow.Add(-time.Minute),
		ExpiresAt: keyedNow.Add(ClaimTTL), Token: "token-a",
	}
}

func TestReadClaim(t *testing.T) {
	t.Parallel()
	committed := pendingClaim()
	committed.State, committed.ResultExpiresAt = ClaimCommitted, keyedNow.Add(time.Hour)
	cases := []struct {
		name    string
		claim   func(Claim) Claim
		env     string
		matches bool
		want    ReadDecision
	}{
		{"a committed claim with a live result is replayed", func(Claim) Claim { return committed }, "prod", true, ReadReplay},
		{"a pending claim younger than the window is still running", func(c Claim) Claim { return c }, "prod", true, ReadPending},
		{"a pending claim older than the window is held as indeterminate, never re-dispatched", func(c Claim) Claim {
			c.StartedAt = keyedNow.Add(-PendingWindow)
			return c
		}, "prod", true, ReadIndeterminate},
		{"an indeterminate claim stays indeterminate", func(c Claim) Claim {
			c.State = ClaimIndeterminate
			return c
		}, "prod", true, ReadIndeterminate},
		{"an unrecognised stored state is indeterminate, not free", func(c Claim) Claim {
			c.State = ClaimUnknown
			return c
		}, "prod", true, ReadIndeterminate},
		{"a different body is a conflict even while the first is running", func(c Claim) Claim { return c }, "prod", false, ReadConflict},
		{"a different body against a committed claim is a conflict", func(Claim) Claim { return committed }, "prod", false, ReadConflict},
		{"a claim from another environment is a store fault before anything else", func(Claim) Claim { return committed }, "dev", false, ReadWrongEnvironment},
		{"an expired claim is expired even for a different body", func(c Claim) Claim {
			c.ExpiresAt = keyedNow
			return c
		}, "prod", false, ReadExpired},
		{"a committed claim whose result has aged out is expired", func(Claim) Claim {
			c := committed
			c.ResultExpiresAt = keyedNow
			return c
		}, "prod", true, ReadExpired},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := ReadClaim(tc.claim(pendingClaim()), tc.env, tc.matches, keyedNow); got != tc.want {
				t.Fatalf("got %d, want %d", got, tc.want)
			}
		})
	}
}

func TestSettle(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name      string
		claim     func(Claim) Claim
		found     bool
		token     string
		hasResult bool
		size      int
		want      SettleDecision
	}{
		{"the holder commits a storable result", func(c Claim) Claim { return c }, true, "token-a", true, 100, SettleCommit},
		{"the holder with no result marks the claim indeterminate", func(c Claim) Claim { return c }, true, "token-a", false, 0, SettleIndeterminate},
		{"a result over the size bound is not stored and the claim is indeterminate", func(c Claim) Claim { return c }, true, "token-a", true, MaxResultBytes + 1, SettleIndeterminate},
		{"a result exactly at the size bound is stored", func(c Claim) Claim { return c }, true, "token-a", true, MaxResultBytes, SettleCommit},
		{"another holder's token writes nothing", func(c Claim) Claim { return c }, true, "token-b", true, 100, SettleLost},
		{"a claim that is no longer pending writes nothing", func(c Claim) Claim {
			c.State = ClaimCommitted
			return c
		}, true, "token-a", true, 100, SettleLost},
		{"a vanished claim writes nothing", func(c Claim) Claim { return c }, false, "token-a", true, 100, SettleLost},
		{"a claim past its expiry is expired", func(c Claim) Claim {
			c.ExpiresAt = keyedNow
			return c
		}, true, "token-a", true, 100, SettleExpired},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := Settle(tc.claim(pendingClaim()), tc.found, tc.token, "prod", tc.hasResult, tc.size, keyedNow)
			if got != tc.want {
				t.Fatalf("got %d, want %d", got, tc.want)
			}
		})
	}
	if got := Settle(pendingClaim(), true, "token-a", "dev", true, 1, keyedNow); got != SettleWrongEnvironment {
		t.Fatalf("a claim from another environment: got %d", got)
	}
}

func TestAdmitKeyed(t *testing.T) {
	t.Parallel()
	const key = "0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b"
	owner := Caller{Name: "backend", UserUID: "uid-test-1"}
	base := KeyedAdmission{Enabled: true, Keys: []string{key}, Environment: "prod", Caller: owner}
	cases := []struct {
		name string
		edit func(*KeyedAdmission)
		want ProtocolCode
	}{
		{"one canonical key from an owner in a known environment may claim", func(*KeyedAdmission) {}, KeyedOK},
		{"no key header is an invalid key", func(in *KeyedAdmission) { in.Keys = nil }, KeyedInvalidKey},
		{"two key headers are an invalid key", func(in *KeyedAdmission) { in.Keys = []string{key, key} }, KeyedInvalidKey},
		{"the kill switch refuses before the key is examined", func(in *KeyedAdmission) {
			in.Enabled, in.Keys = false, []string{"junk"}
		}, KeyedDisabled},
		{"an upper-case key is not canonical", func(in *KeyedAdmission) { in.Keys = []string{strings.ToUpper(key)} }, KeyedInvalidKey},
		{"a proactivity feature can not be keyed", func(in *KeyedAdmission) { in.Caller.UsageFeature = "proactivity_v2_x" }, KeyedProactivity},
		{"a proactivity header can not be keyed", func(in *KeyedAdmission) { in.HeaderNames = []string{"x-omi-proactivity-item"} }, KeyedProactivity},
		{"an unknown environment refuses every keyed call", func(in *KeyedAdmission) { in.Environment = "staging" }, KeyedEnvironment},
		{"a keyed call needs an owner", func(in *KeyedAdmission) { in.Caller.UserUID = "" }, KeyedOwnerRequired},
		{"the environment is checked before the owner", func(in *KeyedAdmission) {
			in.Environment, in.Caller.UserUID = "", ""
		}, KeyedEnvironment},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			in := base
			tc.edit(&in)
			if _, got := AdmitKeyed(in); got != tc.want {
				t.Fatalf("got %q, want %q", got, tc.want)
			}
		})
	}
}

func TestKeyedBody(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		raw  string
		want ProtocolCode
	}{
		"an object without stream is keyable":         {`{"model":"m"}`, KeyedOK},
		"an object with stream false is keyable":      {`{"stream":false}`, KeyedOK},
		"a streaming request can not be keyed":        {`{"stream":true}`, KeyedNonStreamingObject},
		"stream null is not false":                    {`{"stream":null}`, KeyedNonStreamingObject},
		"a non-object body can not be keyed":          {`[1]`, KeyedNonStreamingObject},
		"invalid JSON is an invalid body":             {`{`, KeyedInvalidBody},
		"a body over one mebibyte is too large":       {`"` + strings.Repeat("a", MaxKeyedRequestBytes) + `"`, KeyedTooLarge},
		"invalid UTF-8 is an invalid body":            {"{\"a\":\"\xff\"}", KeyedInvalidBody},
		"trailing data after the object is invalid":   {`{} {}`, KeyedInvalidBody},
		"a number Python reads as infinity is parsed": {`{"n":1e999}`, KeyedOK},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if _, got := KeyedBody([]byte(tc.raw)); got != tc.want {
				t.Fatalf("got %q, want %q", got, tc.want)
			}
		})
	}
}

func TestKeyedStatusAndBodyForEveryCode(t *testing.T) {
	t.Parallel()
	want := map[ProtocolCode]int{
		KeyedOK: 200, KeyedDisabled: 503, KeyedInvalidKey: 400, KeyedOwnerRequired: 400, KeyedProactivity: 400, KeyedEnvironment: 503,
		KeyedTooLarge: 413, KeyedInvalidBody: 400, KeyedNonStreamingObject: 400, KeyedOperationsRoute: 400,
		KeyedOwnerUnavailable: 403, KeyedNotFound: 404, KeyedConflict: 409, KeyedPending: 409, KeyedIndeterminate: 409,
		KeyedExpired: 410, KeyedStoreBusy: 503, KeyedStoreUnavailable: 503, KeyedManagedNotesRequired: 400,
		KeyedNoCompletion: 409,
	}
	for code, status := range want {
		got, retry := KeyedStatus(code)
		if got != status {
			t.Errorf("%s: status %d, want %d", code, got, status)
		}
		if (retry == "2") != (code == KeyedPending || code == KeyedStoreBusy) {
			t.Errorf("%s: Retry-After %q", code, retry)
		}
		body, err := Encode(KeyedErrorBody(code), Format{})
		if err != nil || string(body) != `{"error":{"code":"`+string(code)+`","message":"`+string(code)+`"}}` {
			t.Errorf("%s: body %s", code, body)
		}
	}
}

func TestResultPackingAndExpiry(t *testing.T) {
	t.Parallel()
	status, body, ok := UnpackResult(PackResult(429, []byte(`{"a":1}`)))
	if !ok || status != 429 || string(body) != `{"a":1}` {
		t.Fatalf("round trip gave %d %q %v", status, body, ok)
	}
	if _, _, ok := UnpackResult([]byte{1}); ok {
		t.Fatal("a one-byte plaintext unpacked")
	}
	if Storable(500) || Storable(502) || !Storable(200) || !Storable(429) || Storable(0) {
		t.Fatal("only a response below 500 is a storable result")
	}
	if got := ResultExpiry(keyedNow, keyedNow.Add(time.Hour)); !got.Equal(keyedNow.Add(time.Hour)) {
		t.Fatalf("a result never outlives its claim: %v", got)
	}
	if got := ResultExpiry(keyedNow, keyedNow.Add(ClaimTTL)); !got.Equal(keyedNow.Add(ResultTTL)) {
		t.Fatalf("a result lives one day: %v", got)
	}
	if LookupCode(200) != KeyedOK || LookupCode(400) != KeyedNotFound {
		t.Fatal("only a stored completion can be looked up")
	}
	for _, state := range States() {
		if state != ClaimUnknown && ParseClaimState(state.Text()) != state {
			t.Fatalf("state %d does not round-trip its stored text", state)
		}
	}
	if ParseClaimState("anything-else") != ClaimUnknown {
		t.Fatal("unrecognised stored text must not parse as a known state")
	}
}
