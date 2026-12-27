package gatewaystore

import (
	"bytes"
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// These tests run against the Firestore emulator (scripts/with-firestore.sh). Every id is
// synthetic.

const (
	testSecret = "synthetic-idempotency-secret-0123456789abcdef"
	testOwner  = "uid-test-1"
	testEnv    = "local"
)

var testStart = time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC)

// movable is a clock a test moves by hand.
type movable struct {
	mu  sync.Mutex
	now time.Time
}

func (m *movable) Now() time.Time {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.now
}

func (m *movable) After(time.Duration) <-chan time.Time {
	ch := make(chan time.Time, 1)
	ch <- m.Now()
	return ch
}

func (m *movable) advance(d time.Duration) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.now = m.now.Add(d)
}

type bench struct {
	docstoretest.Bench
	store *Store
	clock *movable
}

func open(t *testing.T) bench {
	t.Helper()
	b := docstoretest.Open(t)
	clk := &movable{now: testStart}
	plans := rules.Plans{Known: []string{"basic", "unlimited", "architect"}, Aliases: map[string]string{"pro": "architect"}}
	store, err := New(b.Store, Config{Secret: testSecret, Plans: plans}, clk, bytes.NewReader(bytes.Repeat([]byte{7}, 1<<12)))
	if err != nil {
		t.Fatal(err)
	}
	return bench{Bench: b, store: store, clock: clk}
}

func callFor(t *testing.T, owner string) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthSignedToken, Tenant: owner}})
}

func operation(id string) gateway.Operation {
	return gateway.Operation{Owner: testOwner, ID: id, Environment: testEnv}
}

func entry(invocation string, ordinal int, cost int64) gateway.LedgerEntry {
	return gateway.LedgerEntry{
		Invocation: rules.Invocation{
			ID: invocation, RequestID: "req-test", Caller: rules.Caller{Name: "backend", UserUID: testOwner},
			Feature: "chat", APISurface: "openai_chat_completions", Payer: rules.PayerOmi, OccurredAt: testStart,
		},
		Attempt: rules.NewAttempt(rules.Attempt{
			Ordinal: ordinal, Provider: "openai", ConfiguredModel: "model-test", Outcome: rules.OutcomeSuccess, ErrorClass: "none",
		}, ""),
		Priced: rules.Priced{Status: rules.CostEstimated, MicroUSD: cost, HasCost: true, Basis: "test"},
	}
}

func keyedCode(t *testing.T, err error) rules.ProtocolCode {
	t.Helper()
	var refusal *gateway.KeyedError
	if !errors.As(err, &refusal) {
		t.Fatalf("want a keyed refusal, got %v", err)
	}
	return refusal.Code
}

func (b bench) fields(t *testing.T, path string) map[string]any {
	t.Helper()
	snapshot, err := b.Raw.Doc(path).Get(context.Background())
	if err != nil {
		t.Fatalf("%s: %v", path, err)
	}
	return snapshot.Data()
}

func TestKeysAreByteCompatibleWithPython(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/python_crypto_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Secret       string `json:"secret"`
		Owner        string `json:"owner"`
		Canonical    string `json:"canonical"`
		Fingerprint  string `json:"fingerprint"`
		KeyVersion   string `json:"key_version"`
		DocumentID   string `json:"document_id"`
		NonceHex     string `json:"nonce_hex"`
		PlaintextHex string `json:"plaintext_hex"`
		SealedHex    string `json:"sealed_hex"`
	}
	if decodeErr := json.Unmarshal(raw, &v); decodeErr != nil {
		t.Fatal(decodeErr)
	}
	ring, err := newKeyRing(v.Secret, "")
	if err != nil {
		t.Fatal(err)
	}
	if ring.active != v.KeyVersion {
		t.Fatalf("key version %s, Python %s", ring.active, v.KeyVersion)
	}
	got, err := ring.fingerprint(v.Owner, ring.active, []byte(v.Canonical))
	if err != nil || got != v.Fingerprint {
		t.Fatalf("fingerprint %s (%v), Python %s", got, err, v.Fingerprint)
	}
	nonce, err := hex.DecodeString(v.NonceHex)
	if err != nil {
		t.Fatal(err)
	}
	plain, err := hex.DecodeString(v.PlaintextHex)
	if err != nil {
		t.Fatal(err)
	}
	sealed, err := ring.seal(v.Owner, ring.active, v.DocumentID, nonce, plain)
	if err != nil || hex.EncodeToString(sealed) != v.SealedHex {
		t.Fatalf("sealed %x (%v), Python %s", sealed, err, v.SealedHex)
	}
	opened, err := ring.open(v.Owner, ring.active, v.DocumentID, sealed)
	if err != nil || !bytes.Equal(opened, plain) {
		t.Fatalf("opened %x (%v)", opened, err)
	}
	if _, err := ring.open(v.Owner, ring.active, "another-operation", sealed); err == nil {
		t.Fatal("a result moved to another operation opened")
	}
	if _, err := ring.open("uid-test-2", ring.active, v.DocumentID, sealed); err == nil {
		t.Fatal("another owner opened the result")
	}
	if _, err := newKeyRing("short", ""); err == nil {
		t.Fatal("a short secret was accepted")
	}
}

func TestACommittedOperationIsReplayedAndItsLedgerRecordIsWrittenWithIt(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-committed")
	canonical := []byte(`[{"model":"m"},"omi_managed",{}]`)
	first, err := b.store.Claim(t.Context(), call, op, "token-a", canonical)
	if err != nil || first.HasReplay {
		t.Fatalf("first claim: %+v %v", first, err)
	}
	if _, actionErr := b.store.Claim(t.Context(), call, op, "token-b", canonical); keyedCode(t, actionErr) != rules.KeyedPending {
		t.Fatalf("a second request while the first runs: %v", actionErr)
	}
	if _, actionErr := b.store.Claim(t.Context(), call, op, "token-b", []byte(`other`)); keyedCode(t, actionErr) != rules.KeyedConflict {
		t.Fatalf("a different body under the same key: %v", actionErr)
	}
	if _, actionErr := b.store.Lookup(t.Context(), call, op); keyedCode(t, actionErr) != rules.KeyedPending {
		t.Fatalf("lookup while pending: %v", actionErr)
	}
	body := []byte(`{"id":"chatcmpl-test"}`)
	e := entry(op.ID, 1, 250)
	e.Invocation.Scope, e.Invocation.Environment = op.ID, testEnv
	committed, err := b.store.Settle(t.Context(), call, op, "token-a", &gateway.Stored{Status: 200, Body: body}, []gateway.LedgerEntry{e})
	if err != nil || !committed {
		t.Fatalf("settle: %v %v", committed, err)
	}
	replay, err := b.store.Claim(t.Context(), call, op, "token-c", canonical)
	if err != nil || !replay.HasReplay || replay.Replay.Status != 200 || !bytes.Equal(replay.Replay.Body, body) {
		t.Fatalf("replay: %+v %v", replay, err)
	}
	looked, err := b.store.Lookup(t.Context(), call, op)
	if err != nil || !bytes.Equal(looked.Body, body) {
		t.Fatalf("lookup: %+v %v", looked, err)
	}
	result := b.fields(t, "users/"+testOwner+"/"+resultsCollection+"/"+op.ID)
	if sealed, ok := result["sealed"].([]byte); !ok || len(sealed) == 0 || bytes.Contains(sealed, []byte("chatcmpl")) {
		t.Fatalf("the stored result is not sealed: %v", result)
	}
	attempt := b.fields(t, attemptsCollection+"/"+op.ID+":1")
	if expires, ok := attempt["ledger_expires_at"].(time.Time); !ok || !expires.Equal(b.store.clock.Now().Add(30*24*time.Hour)) {
		t.Fatalf("unexpected attempt expiry: %v", expires)
	}
	if attempt["idempotency_scope"] != op.ID || attempt["estimated_cost_micro_usd"] != int64(250) || attempt["user_uid"] != testOwner {
		t.Fatalf("ledger record: %v", attempt)
	}
	day := b.fields(t, userDaysCollection+"/2026-12-10_"+uidHash(testOwner))
	if day["attempts"] != int64(1) || day["cost_micro_usd_sum"] != int64(250) || day["cost_openai"] != int64(250) {
		t.Fatalf("rollup: %v", day)
	}
	if _, err := b.store.Settle(t.Context(), call, op, "token-a", &gateway.Stored{Status: 200, Body: body}, nil); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("settling a claim that is no longer pending: %v", err)
	}
}

func TestAnOperationWithNoStorableResultIsHeldAndStillRecordsWhatWasSpent(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-held")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	committed, err := b.store.Settle(t.Context(), call, op, "token-a", nil, []gateway.LedgerEntry{entry(op.ID, 1, 90)})
	if err != nil || committed {
		t.Fatalf("settle without a result: %v %v", committed, err)
	}
	if _, err := b.store.Claim(t.Context(), call, op, "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("a held key must never be claimed again: %v", err)
	}
	if _, err := b.store.Lookup(t.Context(), call, op); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("lookup of a held key: %v", err)
	}
	if !b.Exists(t, attemptsCollection+"/"+op.ID+":1") {
		t.Fatal("the attempt of a held operation was not recorded")
	}
	if b.Exists(t, "users/"+testOwner+"/"+resultsCollection+"/"+op.ID) {
		t.Fatal("a held operation stored a result")
	}
}

func TestAClaimThatNeverSettledIsHeldAfterThePendingWindow(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-crashed")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	b.clock.advance(rules.PendingWindow)
	if _, err := b.store.Claim(t.Context(), call, op, "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("a claim whose holder vanished: %v", err)
	}
	// The absent holder may still commit: a late settle under its own token succeeds.
	committed, err := b.store.Settle(t.Context(), call, op, "token-a", &gateway.Stored{Status: 200, Body: []byte(`{}`)}, nil)
	if err != nil || !committed {
		t.Fatalf("late settle by the holder: %v %v", committed, err)
	}
	if _, err := b.store.Settle(t.Context(), call, operation("op-none"), "token-a", nil, nil); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("settling a claim that does not exist: %v", err)
	}
}

func TestOnlyTheHolderCanSettleAndAnOversizedResultIsNotKept(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-token")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	if _, err := b.store.Settle(t.Context(), call, op, "token-x", &gateway.Stored{Status: 200, Body: []byte(`{}`)}, nil); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("settle under another token: %v", err)
	}
	if b.Exists(t, "users/"+testOwner+"/"+resultsCollection+"/"+op.ID) {
		t.Fatal("another token's result was stored")
	}
	big := &gateway.Stored{Status: 200, Body: bytes.Repeat([]byte("a"), rules.MaxResultBytes+1)}
	if _, err := b.store.Settle(t.Context(), call, op, "token-a", big, nil); keyedCode(t, err) != rules.KeyedIndeterminate {
		t.Fatalf("an oversized result: %v", err)
	}
	if state := b.fields(t, "users/"+testOwner+"/"+claimsCollection+"/"+op.ID)["state"]; state != "indeterminate" {
		t.Fatalf("claim state %v", state)
	}
}

func TestAResultExpiresAfterADayAndAClaimFromAnotherEnvironmentIsRefused(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-expiry")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	if _, err := b.store.Settle(t.Context(), call, op, "token-a", &gateway.Stored{Status: 429, Body: []byte(`{}`)}, nil); err != nil {
		t.Fatal(err)
	}
	other := op
	other.Environment = "prod"
	if _, err := b.store.Claim(t.Context(), call, other, "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedStoreUnavailable {
		t.Fatalf("a claim written by another environment: %v", err)
	}
	if looked, err := b.store.Lookup(t.Context(), call, op); err != nil || looked.Status != 429 {
		t.Fatalf("a stored refusal is returned as stored: %+v %v", looked, err)
	}
	b.clock.advance(rules.ResultTTL)
	if _, err := b.store.Claim(t.Context(), call, op, "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedExpired {
		t.Fatalf("after the result's lifetime: %v", err)
	}
}

func TestAResultSealedBeforeAKeyRotationIsStillReadable(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-rotated")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	if _, err := b.store.Settle(t.Context(), call, op, "token-a", &gateway.Stored{Status: 200, Body: []byte(`{"a":1}`)}, nil); err != nil {
		t.Fatal(err)
	}
	const next = "synthetic-rotated-secret-fedcba9876543210-abcdef"
	rotated, err := New(b.Store, Config{Secret: next, Secondary: testSecret}, b.clock, bytes.NewReader(make([]byte, 64)))
	if err != nil {
		t.Fatal(err)
	}
	replay, err := rotated.Claim(t.Context(), call, op, "token-b", []byte("c"))
	if err != nil || string(replay.Replay.Body) != `{"a":1}` {
		t.Fatalf("replay after rotation: %+v %v", replay, err)
	}
	dropped, err := New(b.Store, Config{Secret: next}, b.clock, bytes.NewReader(make([]byte, 64)))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := dropped.Claim(t.Context(), call, op, "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedStoreUnavailable {
		t.Fatalf("a claim whose key is gone: %v", err)
	}
}

func TestNothingIsWrittenForAnAccountBeingDeleted(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-deleting")
	if _, err := b.store.Claim(t.Context(), call, op, "token-a", []byte("c")); err != nil {
		t.Fatal(err)
	}
	b.Mark(t, testOwner, map[string]any{"wipe_status": "pending"})
	result := &gateway.Stored{Status: 200, Body: []byte(`{}`)}
	if _, err := b.store.Settle(t.Context(), call, op, "token-a", result, []gateway.LedgerEntry{entry(op.ID, 1, 10)}); keyedCode(t, err) != rules.KeyedOwnerUnavailable {
		t.Fatalf("settle after the deletion marker: %v", err)
	}
	if _, err := b.store.Claim(t.Context(), call, operation("op-new"), "token-b", []byte("c")); keyedCode(t, err) != rules.KeyedOwnerUnavailable {
		t.Fatalf("claim after the deletion marker: %v", err)
	}
	if _, err := b.store.Lookup(t.Context(), call, op); keyedCode(t, err) != rules.KeyedOwnerUnavailable {
		t.Fatalf("lookup after the deletion marker: %v", err)
	}
	if got := b.store.Record(t.Context(), call, testOwner, []gateway.LedgerEntry{entry("inv-deleting", 1, 10)}); got != gateway.DeliveryAccountDeleted {
		t.Fatalf("ledger write after the deletion marker: %s", got)
	}
	for _, path := range []string{
		"users/" + testOwner + "/" + resultsCollection + "/" + op.ID, "users/" + testOwner + "/" + claimsCollection + "/op-new",
		attemptsCollection + "/" + op.ID + ":1", attemptsCollection + "/inv-deleting:1",
		userDaysCollection + "/2026-12-10_" + uidHash(testOwner),
	} {
		if b.Exists(t, path) {
			t.Errorf("%s was written for an account being deleted", path)
		}
	}
}

func TestRecordWritesEachAttemptOnceAndAttributesThePlan(t *testing.T) {
	t.Parallel()
	b := open(t)
	call := callFor(t, testOwner)
	if _, err := b.Raw.Doc("users/"+testOwner).Set(context.Background(), map[string]any{"subscription": map[string]any{"plan": "pro"}}); err != nil {
		t.Fatal(err)
	}
	failedAttempt := entry("inv-1", 1, 0)
	failedAttempt.Attempt.Outcome, failedAttempt.Attempt.ErrorClass = rules.OutcomeError, "provider_5xx_omi_paid"
	failedAttempt.Priced = rules.Priced{Status: rules.CostIndeterminate, Basis: "test"}
	entries := []gateway.LedgerEntry{failedAttempt, entry("inv-1", 2, 400)}
	if got := b.store.Record(t.Context(), call, testOwner, entries); got != gateway.DeliveryWritten {
		t.Fatalf("first write: %s", got)
	}
	if got := b.store.Record(t.Context(), call, testOwner, entries); got != gateway.DeliveryDuplicate {
		t.Fatalf("the same attempts again: %s", got)
	}
	second := b.fields(t, attemptsCollection+"/inv-1:2")
	if second["plan_id"] != "architect" || second["subscription_tier"] != "pro" || second["plan_attribution_status"] != "complete" {
		t.Fatalf("plan attribution: %v", second)
	}
	day := b.fields(t, userDaysCollection+"/2026-12-10_"+uidHash(testOwner))
	if day["attempts"] != int64(2) || day["cost_micro_usd_sum"] != int64(400) || day["attempts_unpriced"] != int64(1) || day["fc_chat"] != int64(400) {
		t.Fatalf("rollup after a duplicate write must count each attempt once: %v", day)
	}
	if got := b.store.Record(t.Context(), callFor(t, "uid-test-2"), testOwner, entries); got != gateway.DeliveryFailed {
		t.Fatalf("a call for one tenant writing another's ledger: %s", got)
	}
}

func TestUnownedLedgerOnlyAcceptsUnownedAttempts(t *testing.T) {
	t.Parallel()
	b := open(t)
	call := callFor(t, "")
	owned := entry("inv-owned", 1, 10)
	unowned := entry("inv-unowned", 1, 10)
	unowned.Invocation.Caller.UserUID = ""
	if got := b.store.Record(t.Context(), call, "", []gateway.LedgerEntry{unowned, owned}); got != gateway.DeliveryFailed {
		t.Fatalf("mixed batch: %s", got)
	}
	if got := b.store.Record(t.Context(), callFor(t, testOwner), "", []gateway.LedgerEntry{unowned}); got != gateway.DeliveryFailed {
		t.Fatalf("owned call: %s", got)
	}
	b.store.disableAttemptTTL = true
	entries := []gateway.LedgerEntry{unowned}
	if got := b.store.Record(t.Context(), call, "", entries); got != gateway.DeliveryWritten {
		t.Fatalf("first unowned write: %s", got)
	}
	if got := b.store.Record(t.Context(), call, "", entries); got != gateway.DeliveryDuplicate {
		t.Fatalf("repeated unowned write: %s", got)
	}
	fields := b.fields(t, attemptsCollection+"/inv-unowned:1")
	if _, stamped := fields["ledger_expires_at"]; stamped {
		t.Fatal("TTL disabled but attempt stamped")
	}
	if uid, present := fields["user_uid"]; !present || uid != nil {
		t.Fatalf("unowned user_uid: %v, present=%t", uid, present)
	}
}

func TestConcurrentRequestsWithOneKeyProduceOneClaim(t *testing.T) {
	t.Parallel()
	b := open(t)
	call, op := callFor(t, testOwner), operation("op-race")
	const racers = 8
	var wg sync.WaitGroup
	results := make([]error, racers)
	for i := range racers {
		wg.Go(func() {
			_, results[i] = b.store.Claim(t.Context(), call, op, "token-"+string(rune('a'+i)), []byte("c"))
		})
	}
	wg.Wait()
	holders := 0
	for _, err := range results {
		if err == nil {
			holders++
		} else if keyedCode(t, err) != rules.KeyedPending {
			t.Fatalf("a losing request: %v", err)
		}
	}
	if holders != 1 {
		t.Fatalf("%d requests hold the claim, want exactly 1", holders)
	}
}

// The refusal would last for ClaimTTL: 30 days for a request that never ran.
func TestAClaimWhoseCommitReplyWasLostIsNotRefusedByItself(t *testing.T) {
	b, lost := docstoretest.OpenLossy(t, "claim_token")
	store, err := New(b.Store, Config{Secret: testSecret}, &movable{now: testStart}, bytes.NewReader(bytes.Repeat([]byte{7}, 1<<12)))
	if err != nil {
		t.Fatal(err)
	}
	call, op := callFor(t, testOwner), operation("op-lost")
	claimed, err := store.Claim(t.Context(), call, op, "mine", []byte("c"))
	if err != nil || claimed.Token != "mine" || claimed.HasReplay || lost() != 1 {
		t.Fatalf("claim = %+v, %v after %d lost replies", claimed, err, lost())
	}
	if _, err = store.Claim(t.Context(), call, op, "other", []byte("c")); keyedCode(t, err) != rules.KeyedPending {
		t.Fatal(err)
	}
}
