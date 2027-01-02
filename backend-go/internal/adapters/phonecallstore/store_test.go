package phonecallstore_test

import (
	"errors"
	"fmt"
	"maps"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const (
	owner = "uid-test-1"
	other = "uid-test-2"
	phone = "+15550100001"
	// secret is a synthetic deployment secret, the one the Python fixture was sealed under.
	secret = "omi_test_secret_0123456789abcdef0123456789"
	// pythonSealed is utils.encryption.encrypt("+15550100001", "uid-test-1") under secret,
	// produced by the Python module with a fixed nonce.
	pythonSealed = "AAECAwQFBgcICQoLOtQ/Xb9+Ou687FnCgZKBYfvjRH/VEh9G68hRRQ=="
	// phoneHash is hashlib.sha256("+15550100001".encode()).hexdigest().
	phoneHash = "bfb65de6e0f430140757d752965feeb68271d9705b29802200b78e91a420db8d"
)

func at() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 123456789, time.UTC) }

type bench struct {
	docstoretest.Bench
	store *phonecallstore.Store
	codec crypt.Codec
	call  apix.Call
}

func open(t *testing.T) bench {
	t.Helper()
	b := docstoretest.Open(t)
	var mu sync.Mutex
	next := 0
	ids := func() (string, error) {
		mu.Lock()
		defer mu.Unlock()
		next++
		return fmt.Sprintf("pn-new-%d", next), nil
	}
	codec := crypt.New(secret)
	return bench{Bench: b, codec: codec, store: phonecallstore.New(b.Store, codec, ids), call: apitest.CallForTest(t, owner)}
}

func numberPath(uid, id string) string { return "users/" + uid + "/phone_numbers/" + id }

func TestRemoveLookupTreatsEmptyRecordAsAbsent(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.put(t, numberPath(owner, "empty"), map[string]any{})
	b.number(t, "sibling", phone, true, nil)
	if _, err := b.store.Get(t.Context(), b.call, "empty"); !errors.Is(err, phonecalls.ErrNumberNotFound) {
		t.Fatalf("empty lookup: %v", err)
	}
	if !b.Exists(t, numberPath(owner, "sibling")) {
		t.Fatal("lost sibling")
	}
}

func pendingPath() string { return "pending_verifications/" + phoneHash }

func (b bench) put(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (b bench) read(t *testing.T, path string) map[string]any {
	t.Helper()
	snapshot, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snapshot.Data()
}

// number seeds a record as Python writes one at the standard level; extra overrides or adds.
func (b bench) number(t *testing.T, id, number string, primary bool, extra map[string]any) {
	t.Helper()
	fields := map[string]any{"id": id, "phone_number": number, "friendly_name": number, "twilio_sid": "PN" + id,
		"verified_at": "2026-12-01T10:00:00+00:00", "is_primary": primary, "data_protection_level": "standard"}
	maps.Copy(fields, extra)
	b.put(t, numberPath(owner, id), fields)
}

// pythonPending seeds the pending row as Python writes it after Twilio accepted a call.
func (b bench) pythonPending(t *testing.T, uid string, age time.Duration) {
	t.Helper()
	b.put(t, pendingPath(), map[string]any{"uid": uid, "phone_number_hash": phoneHash,
		"created_at": rules.ISOTime(at().Add(-age))})
}

func (b bench) count(t *testing.T) int {
	t.Helper()
	all, err := b.Raw.Collection("users/" + owner + "/phone_numbers").Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	return len(all)
}

func TestANumberSealedByPythonOpensAndOneThatDoesNotOpenIsAnErrorNeverText(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.number(t, "a", pythonSealed, true, map[string]any{"data_protection_level": "enhanced", "phone_number_hash": phoneHash, "friendly_name": nil})
	numbers, err := b.store.List(t.Context(), b.call)
	if err != nil || len(numbers) != 1 || numbers[0].PhoneNumber != phone || numbers[0].FriendlyName != nil {
		t.Fatalf("List = %+v, %v", numbers, err)
	}
	if number, found, err := b.store.Primary(t.Context(), b.call); err != nil || !found || number != phone {
		t.Fatalf("Primary = %q, %v, %v", number, found, err)
	}
	// The same envelope under another owner's key, and a value that is no envelope at all.
	for name, stored := range map[string]string{"sealed for another owner": pythonSealed, "not an envelope": phone} {
		c := open(t)
		c.call = apitest.CallForTest(t, other)
		c.put(t, numberPath(other, "a"), map[string]any{"id": "a", "phone_number": stored, "verified_at": "x",
			"is_primary": true, "data_protection_level": "enhanced"})
		if _, err := c.store.List(t.Context(), c.call); !errors.Is(err, phonecalls.ErrNumberUnreadable) {
			t.Errorf("%s: List err = %v", name, err)
		}
		if number, found, err := c.store.Primary(t.Context(), c.call); !errors.Is(err, phonecalls.ErrNumberUnreadable) || found || number != "" {
			t.Errorf("%s: Primary = %q, %v, %v", name, number, found, err)
		}
	}
}

func TestListServesRecordsInDocumentOrderAndRefusesOneTheWireModelWould(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.number(t, "b", "+15550100002", false, map[string]any{"friendly_name": nil})
	b.number(t, "a", phone, true, nil)
	numbers, err := b.store.List(t.Context(), b.call)
	if err != nil || len(numbers) != 2 || numbers[0].ID != "a" || !numbers[0].IsPrimary || *numbers[0].FriendlyName != phone ||
		numbers[1].ID != "b" || numbers[1].FriendlyName != nil || numbers[1].VerifiedAt != "2026-12-01T10:00:00+00:00" {
		t.Fatalf("List = %+v, %v", numbers, err)
	}
	for name, extra := range map[string]map[string]any{
		"no verified_at":                   {"verified_at": nil},
		"is_primary that is a number":      {"is_primary": int64(1)},
		"a friendly name that is not text": {"friendly_name": int64(7)},
		"an id that is not text":           {"id": int64(7)},
	} {
		c := open(t)
		c.number(t, "a", phone, true, extra)
		if _, err := c.store.List(t.Context(), c.call); !errors.Is(err, phonecalls.ErrNumberMalformed) {
			t.Errorf("%s: err = %v", name, err)
		}
	}
	if numbers, err := open(t).store.List(t.Context(), b.call); err != nil || len(numbers) != 0 {
		t.Fatalf("an owner with no records lists none: %+v, %v", numbers, err)
	}
}

// The page is 500 records. A page that comes back full may have been cut short, so it is
// refused: the most records an owner is served is 499.
func TestAListThatFillsThePageIsRefusedNotCutShort(t *testing.T) {
	t.Parallel()
	b := open(t)
	writer := b.Raw.BulkWriter(t.Context())
	for i := range 499 {
		id := fmt.Sprintf("n%03d", i)
		if _, err := writer.Set(b.Raw.Doc(numberPath(owner, id)), map[string]any{"id": id, "phone_number": phone,
			"verified_at": "2026-12-01T10:00:00+00:00", "is_primary": i == 0, "data_protection_level": "standard"}); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()
	if numbers, err := b.store.List(t.Context(), b.call); err != nil || len(numbers) != 499 {
		t.Fatalf("499 records are served whole: %d, %v", len(numbers), err)
	}
	b.number(t, "n499", phone, false, nil)
	if _, err := b.store.List(t.Context(), b.call); !errors.Is(err, phonecalls.ErrNumbersOverflow) {
		t.Fatalf("500 records: err = %v, want ErrNumbersOverflow", err)
	}
	if number, found, err := b.store.Primary(t.Context(), b.call); err != nil || !found || number != phone {
		t.Fatalf("the primary still resolves in a full collection: %q, %v, %v", number, found, err)
	}
}

func TestPrimaryIsTheFirstRecordMarkedPrimaryElseTheFirst(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, found, err := b.store.Primary(t.Context(), b.call); err != nil || found {
		t.Fatalf("no records, no primary: %v, %v", found, err)
	}
	b.number(t, "a", "+15550100002", false, nil)
	b.number(t, "b", phone, false, nil)
	if number, _, err := b.store.Primary(t.Context(), b.call); err != nil || number != "+15550100002" {
		t.Fatalf("with none marked, the first: %q, %v", number, err)
	}
	b.number(t, "b", phone, true, nil)
	b.number(t, "c", "+15550100003", true, nil)
	if number, _, err := b.store.Primary(t.Context(), b.call); err != nil || number != phone {
		t.Fatalf("the marked one: %q, %v", number, err)
	}
}

func TestGetAndDeleteActOnTheOwnersRecordOnly(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.number(t, "a", "does-not-open", true, map[string]any{"data_protection_level": "enhanced"})
	b.put(t, numberPath(other, "z"), map[string]any{"id": "z", "twilio_sid": "PNz"})
	record, err := b.store.Get(t.Context(), b.call, "a")
	if err != nil || record != (phonecalls.Record{ID: "a", ProviderSID: "PNa"}) {
		t.Fatalf("a record whose number does not open can still be read for removal: %+v, %v", record, err)
	}
	for _, id := range []string{"z", "missing", "..", ""} {
		if _, err := b.store.Get(t.Context(), b.call, id); !errors.Is(err, phonecalls.ErrNumberNotFound) {
			t.Errorf("Get(%q) err = %v", id, err)
		}
	}
	if err := b.store.Delete(t.Context(), b.call, "a"); err != nil || b.Exists(t, numberPath(owner, "a")) {
		t.Fatalf("Delete: %v", err)
	}
	if err := b.store.Delete(t.Context(), b.call, "z"); err != nil || !b.Exists(t, numberPath(other, "z")) {
		t.Fatalf("another owner's record is out of reach: %v", err)
	}
}

func TestBeginWritesTheIntentBeforeTheCallAndPaysOncePerOperation(t *testing.T) {
	t.Parallel()
	b := open(t)
	begun, err := b.store.Begin(t.Context(), b.call, phone, "op-1", at())
	if err != nil || begun.Decision != rules.Start || begun.Already {
		t.Fatalf("Begin = %+v, %v", begun, err)
	}
	row := b.read(t, pendingPath())
	if _, isClaim := row["uid"]; isClaim || row["claimant"] != owner || row["operation"] != "op-1" ||
		row["phone_number_hash"] != phoneHash || row["created_at"] != "2026-12-10T21:38:49.123456+00:00" {
		t.Fatalf("an intent carries no uid, so neither runtime reads it as a claim: %v", row)
	}
	again, err := b.store.Begin(t.Context(), b.call, phone, "op-1", at().Add(time.Minute))
	if err != nil || again.Decision != rules.Held {
		t.Fatalf("the same operation with no recorded answer is held: %+v, %v", again, err)
	}
	theirs := apitest.CallForTest(t, other)
	held, err := b.store.Begin(t.Context(), theirs, phone, "op-9", at().Add(time.Minute))
	if err != nil || held.Decision != rules.Held {
		t.Fatalf("another user is held while the claim stands: %+v, %v", held, err)
	}
	answer := phonecalls.Validation{VerificationSID: "CAtest1", PhoneNumber: phone, ValidationCode: "123456"}
	if err = b.store.Placed(t.Context(), theirs, phone, "op-1", answer); err != nil || b.read(t, pendingPath())["uid"] != nil {
		t.Fatalf("only the operation that wrote the intent records its answer: %v", err)
	}
	if err = b.store.Placed(t.Context(), b.call, phone, "op-1", answer); err != nil {
		t.Fatal(err)
	}
	row = b.read(t, pendingPath())
	sealed := fmt.Sprint(row["result"])
	if row["uid"] != owner || row["result"] == nil || row["created_at"] != "2026-12-10T21:38:49.123456+00:00" {
		t.Fatalf("an accepted call makes the row a claim: %v", row)
	}
	plain, err := b.codec.Open(owner, sealed)
	if err != nil || string(plain) != `{"verification_sid":"CAtest1","validation_code":"123456"}` {
		t.Fatalf("the answer is sealed for the owner: %s, %v", plain, err)
	}
	replay, err := b.store.Begin(t.Context(), b.call, phone, "op-1", at().Add(time.Minute))
	if err != nil || replay.Decision != rules.Replay || replay.Result != answer {
		t.Fatalf("a retry of the operation is answered from the record: %+v, %v", replay, err)
	}
	fresh, err := b.store.Begin(t.Context(), b.call, phone, "op-2", at().Add(time.Minute))
	row = b.read(t, pendingPath())
	if _, isClaim := row["uid"]; err != nil || fresh.Decision != rules.Start || isClaim || row["operation"] != "op-2" || row["result"] != nil {
		t.Fatalf("a new request by the claimant starts again with a clean intent: %+v, %v, %v", fresh, err, row)
	}
}

func TestBeginRefusesANumberTheOwnerAlreadyHasAndAnUnreadableAnswerIsHeld(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.number(t, "a", pythonSealed, true, map[string]any{"data_protection_level": "enhanced", "phone_number_hash": phoneHash})
	begun, err := b.store.Begin(t.Context(), b.call, phone, "op-1", at())
	if err != nil || !begun.Already || b.Exists(t, pendingPath()) {
		t.Fatalf("a sealed record is found by its hash and nothing is written: %+v, %v", begun, err)
	}
	c := open(t)
	c.number(t, "a", phone, true, nil)
	if begun, err := c.store.Begin(t.Context(), c.call, phone, "op-1", at()); err != nil || !begun.Already {
		t.Fatalf("a plain record is found by its number: %+v, %v", begun, err)
	}
	d := open(t)
	d.put(t, pendingPath(), map[string]any{"uid": owner, "claimant": owner, "operation": "op-1", "result": "not-an-envelope",
		"created_at": rules.ISOTime(at())})
	if begun, err := d.store.Begin(t.Context(), d.call, phone, "op-1", at()); err != nil || begun.Decision != rules.Held {
		t.Fatalf("an answer that does not open is held, never paid again: %+v, %v", begun, err)
	}
}

func TestWithdrawDeletesOnlyTheOperationsOwnIntent(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.store.Begin(t.Context(), b.call, phone, "op-1", at()); err != nil {
		t.Fatal(err)
	}
	if err := b.store.Withdraw(t.Context(), b.call, phone, "op-2"); err != nil || !b.Exists(t, pendingPath()) {
		t.Fatalf("another operation's intent stays: %v", err)
	}
	if err := b.store.Withdraw(t.Context(), b.call, phone, "op-1"); err != nil || b.Exists(t, pendingPath()) {
		t.Fatalf("the operation's own intent goes: %v", err)
	}
	if err := b.store.Withdraw(t.Context(), b.call, phone, "op-1"); err != nil {
		t.Fatalf("withdrawing nothing is not an error: %v", err)
	}
}

func TestStandingReadsARowPythonWroteAndDropDeletesOnlyAnExpiredOne(t *testing.T) {
	t.Parallel()
	b := open(t)
	if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.Claim != rules.NotMine {
		t.Fatalf("no row: %+v, %v", standing, err)
	}
	b.pythonPending(t, owner, time.Minute)
	if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.Claim != rules.Mine {
		t.Fatalf("Python's row for me: %+v, %v", standing, err)
	}
	if err := b.store.Drop(t.Context(), b.call, phone, at()); err != nil || !b.Exists(t, pendingPath()) {
		t.Fatalf("a standing row is not dropped: %v", err)
	}
	b.pythonPending(t, other, time.Minute)
	if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.Claim != rules.NotMine {
		t.Fatalf("Python's row for someone else: %+v, %v", standing, err)
	}
	b.put(t, pendingPath(), map[string]any{"uid": owner, "created_at": at().Add(-time.Minute)})
	if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.Claim != rules.Mine {
		t.Fatalf("a stored timestamp dates the row too: %+v, %v", standing, err)
	}
	for name, fields := range map[string]map[string]any{
		"past the TTL":             {"uid": owner, "created_at": rules.ISOTime(at().Add(-301 * time.Second))},
		"no created_at":            {"uid": owner},
		"an unreadable created_at": {"uid": owner, "created_at": "yesterday"},
	} {
		b.put(t, pendingPath(), fields)
		if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.Claim != rules.Expired {
			t.Errorf("%s: %+v, %v", name, standing, err)
		}
		if err := b.store.Drop(t.Context(), b.call, phone, at()); err != nil || b.Exists(t, pendingPath()) {
			t.Errorf("%s: an expired row is dropped: %v", name, err)
		}
	}
	b.number(t, "a", phone, true, nil)
	b.pythonPending(t, other, time.Minute)
	if standing, err := b.store.Standing(t.Context(), b.call, phone, at()); err != nil || standing.RecordID != "a" {
		t.Fatalf("a record answers before the pending row is looked at: %+v, %v", standing, err)
	}
}

func TestSaveRecordsTheNumberAtTheOwnersLevelAndConsumesTheClaim(t *testing.T) {
	t.Parallel()
	name := phone
	callerID := phonecalls.CallerID{SID: "PNtest1", FriendlyName: &name}

	b := open(t)
	b.put(t, "users/"+owner, map[string]any{"data_protection_level": "standard"})
	b.pythonPending(t, owner, time.Minute)
	id, err := b.store.Save(t.Context(), b.call, phone, callerID, at())
	row := b.read(t, numberPath(owner, "pn-new-1"))
	_, hashed := row["phone_number_hash"]
	if err != nil || id != "pn-new-1" || hashed || row["phone_number"] != phone || row["friendly_name"] != phone ||
		row["twilio_sid"] != "PNtest1" || row["verified_at"] != "2026-12-10T21:38:49.123456+00:00" || row["is_primary"] != true ||
		row["data_protection_level"] != "standard" || row["id"] != "pn-new-1" || len(row) != 7 {
		t.Fatalf("a standard record is Python's document: %v, %v", row, err)
	}
	if b.Exists(t, pendingPath()) {
		t.Fatal("the claim is consumed with the record, in one transaction")
	}

	c := open(t) // no users/{uid} document: the level is enhanced
	c.number(t, "older", "+15550100009", true, nil)
	c.pythonPending(t, owner, time.Minute)
	id, err = c.store.Save(t.Context(), c.call, phone, callerID, at())
	row = c.read(t, numberPath(owner, "pn-new-1"))
	plain, openErr := c.codec.Open(owner, fmt.Sprint(row["phone_number"]))
	if err != nil || id != "pn-new-1" || openErr != nil || string(plain) != phone || row["phone_number_hash"] != phoneHash ||
		row["friendly_name"] != nil || row["is_primary"] != false || row["data_protection_level"] != "enhanced" || len(row) != 8 {
		t.Fatalf("an enhanced record seals the number, stores its hash and no friendly name: %v, %v", row, err)
	}
	if again, err := c.store.Save(t.Context(), c.call, phone, callerID, at()); err != nil || again != "pn-new-1" || c.count(t) != 2 {
		t.Fatalf("a second save returns the record that exists: %q, %v", again, err)
	}
}

func TestSaveWritesNothingWithoutTheCallersStandingClaim(t *testing.T) {
	t.Parallel()
	for name, seed := range map[string]func(bench){
		"no pending row":       func(bench) {},
		"another user's claim": func(b bench) { b.pythonPending(t, other, time.Minute) },
		"an expired claim":     func(b bench) { b.pythonPending(t, owner, 301*time.Second) },
		"an intent not accepted": func(b bench) {
			b.put(t, pendingPath(), map[string]any{"claimant": owner, "operation": "op", "created_at": rules.ISOTime(at())})
		},
	} {
		b := open(t)
		seed(b)
		if _, err := b.store.Save(t.Context(), b.call, phone, phonecalls.CallerID{SID: "PNtest1"}, at()); !errors.Is(err, phonecalls.ErrClaimLost) || b.count(t) != 0 {
			t.Errorf("%s: err = %v, records %d", name, err, b.count(t))
		}
	}
}

func TestTwoConcurrentPollsMakeOneRecord(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.pythonPending(t, owner, time.Minute)
	ids, errs := make([]string, 6), make([]error, 6)
	var wg sync.WaitGroup
	for i := range ids {
		wg.Go(func() {
			ids[i], errs[i] = b.store.Save(t.Context(), b.call, phone, phonecalls.CallerID{SID: "PNtest1"}, at())
		})
	}
	wg.Wait()
	for i, err := range errs {
		if err != nil || ids[i] != ids[0] {
			t.Fatalf("poll %d: %q, %v (first %q)", i, ids[i], err, ids[0])
		}
	}
	if b.count(t) != 1 || b.read(t, numberPath(owner, ids[0]))["is_primary"] != true {
		t.Fatalf("records = %d", b.count(t))
	}
}

func TestAnOwnerBeingDeletedIsRefusedByTheStoreAndNothingIsWritten(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.number(t, "a", "+15550100009", true, nil)
	b.pythonPending(t, owner, time.Minute)
	b.Mark(t, owner, map[string]any{"wipe_status": "wiping"})
	_, err := b.store.Save(t.Context(), b.call, phone, phonecalls.CallerID{SID: "PNtest1"}, at())
	if !errors.Is(err, docstore.ErrOwnerDeleting) || !errors.Is(err, phonecalls.ErrRecordRefused) || b.count(t) != 1 || !b.Exists(t, pendingPath()) {
		t.Fatalf("Save: %v", err)
	}
	if _, err := b.store.Begin(t.Context(), b.call, "+15550100003", "op", at()); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("Begin: %v", err)
	}
	if _, err := b.store.List(t.Context(), b.call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("List: %v", err)
	}
	if _, err := b.store.Config(t.Context(), b.call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("Config: %v", err)
	}
	if err := b.store.Delete(t.Context(), b.call, "a"); !errors.Is(err, docstore.ErrOwnerDeleting) || !b.Exists(t, numberPath(owner, "a")) {
		t.Fatalf("Delete: %v", err)
	}
}

func TestConfigIsTheStoredOverrideOrNothing(t *testing.T) {
	t.Parallel()
	b := open(t)
	if config, err := b.store.Config(t.Context(), b.call); err != nil || config != nil {
		t.Fatalf("no document: %v, %v", config, err)
	}
	b.put(t, "phone_call_config/default", map[string]any{"free_plan": map[string]any{"monthly_call_limit": int64(3)}})
	config, err := b.store.Config(t.Context(), b.call)
	limits, ruleErr := rules.Effective(rules.Plan{Profile: rules.ProfileFree}, config)
	if err != nil || ruleErr != nil || limits.MonthlyCalls == nil || *limits.MonthlyCalls != 3 {
		t.Fatalf("the stored override reaches the rule with its types: %v, %v, %v", config, err, ruleErr)
	}
}

func TestUUID4IsAVersionFourUUID(t *testing.T) {
	t.Parallel()
	id, err := phonecallstore.UUID4()
	if err != nil || len(id) != 36 || id[14] != '4' || (id[19] != '8' && id[19] != '9' && id[19] != 'a' && id[19] != 'b') {
		t.Fatalf("UUID4 = %q, %v", id, err)
	}
}
