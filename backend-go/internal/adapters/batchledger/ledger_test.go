package batchledger

import (
	"context"
	"errors"
	"maps"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	ownerID           = "synthetic-owner"
	ownerCollection   = "batch_pipeline_local_owners"
	contentCollection = "sync_content_ledger_local"
	contentPath       = "users/" + ownerID + "/" + contentCollection + "/content"
	conversationPath  = "users/" + ownerID + "/conversations/target"
	// privacyPath uses the key produced by Python for synthetic-owner.
	privacyPath     = privacyCollection + "/90f9d7c2dc3a74b071652feddec532207e1aad02a37030875aa70b9266e8a4e8"
	globalEpochPath = "batch_pipeline_privacy_global/epoch"
	deletedPath     = "users/" + ownerID + "/" + tombstones + "/target"
)

type testMeter struct {
	mu     sync.Mutex
	counts map[string]int
}

func (m *testMeter) ObserveWork(_ queue.Guarded, value batch.Measurement) { m.add(value) }

func (m *testMeter) ObserveAdmission(_ queue.Admitting, value batch.Measurement) { m.add(value) }

func (m *testMeter) add(value batch.Measurement) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.counts[value.Operation] += value.Count
}

type fixture struct {
	bench  docstoretest.Bench
	ledger *Ledger
	owner  batch.Owner
	pin    string
	meter  *testMeter
}

func setup(t *testing.T) fixture {
	t.Helper()
	bench := docstoretest.Open(t)
	meter := &testMeter{counts: make(map[string]int)}
	ledger, err := New(bench.Store, clock.System{}, meter, Config{
		OwnerCollection: ownerCollection, ContentCollection: contentCollection,
	})
	if err != nil {
		t.Fatal(err)
	}
	f := fixture{
		bench: bench, ledger: ledger, owner: batch.Owner{ID: ownerID, Epoch: 5},
		pin: ownerCollection + "/" + ownerKey(ownerID), meter: meter,
	}
	f.put(t, f.pin, map[string]any{"batch_engine": "go", "batch_engine_epoch": 5, "revision": 3, "preserved": true})
	f.put(t, privacyPath, privacyFields(7, "", "0123456789abcdef0123456789abcdef"))
	f.put(t, globalEpochPath, epochFields(false))
	return f
}

func privacyFields(generation int64, flag, token string) map[string]any {
	fields := map[string]any{
		"generation": generation, "blocked": false, "purging": false, "memo_blocked": false,
		"memo_token": token, "memo_schema": 1,
	}
	if flag != "" {
		fields[flag] = true
	}
	return fields
}

func epochFields(frozen bool) map[string]any {
	return map[string]any{"frozen": frozen, "seq": 1, "value": "0123456789abcdef"}
}

func (f fixture) receipt() batch.AdmissionReceipt {
	return batch.AdmissionReceipt{
		Authority: batch.Authority{
			Owner: f.owner, PrivacyGeneration: 7, UploadID: "upload", ContentID: "content",
			ConversationIDs: []string{"target", "source", "source"},
		},
		Digest: "envelope-digest", Accepted: time.Date(2026, 12, 4, 0, 0, 0, 0, time.UTC),
	}
}

func (f fixture) put(t *testing.T, path string, value any) {
	t.Helper()
	if _, err := f.bench.Raw.Doc(path).Set(t.Context(), value); err != nil {
		t.Fatal(err)
	}
}

func (f fixture) row(t *testing.T, path string) (time.Time, map[string]any) {
	t.Helper()
	snapshot, err := f.bench.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snapshot.UpdateTime, snapshot.Data()
}

func (f fixture) bind(t *testing.T) batch.AdmissionReceipt {
	t.Helper()
	r, err := f.ledger.BindAdmission(t.Context(), queue.AdmittingForTest(t, ownerID), f.receipt())
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestAdmissionBridgeReplaysFirstHandleAndMetersFence(t *testing.T) {
	t.Parallel()
	f := setup(t)
	first := f.bind(t)
	if got, want := f.meter.counts, (map[string]int{"privacy_read": 5, "read": 2, "write": 1}); !maps.Equal(got, want) {
		t.Fatalf("bind counts = %v, want %v", got, want)
	}
	version, row := f.row(t, contentPath)
	if row["job_id"] != first.Authority.UploadID || row["status"] != "processing" ||
		row["dispatch_protocol"] != "batch_v1" || row["engine_epoch"] != first.Authority.Owner.Epoch {
		t.Fatal("missing public ledger binding")
	}
	a := queue.AdmittingForTest(t, ownerID)
	proposed := first
	proposed.Authority.UploadID = "other-handle"
	proposed.Accepted = first.Accepted.Add(time.Hour)
	replayed, err := f.ledger.BindAdmission(t.Context(), a, proposed)
	if err != nil || replayed.Authority.UploadID != first.Authority.UploadID || !replayed.Accepted.Equal(first.Accepted) {
		t.Fatalf("replayed first handle = %v, err = %v", replayed, err)
	}
	observed, err := f.ledger.ObserveAdmission(t.Context(), a, proposed.Authority)
	if err != nil || observed.Existing == nil || observed.Existing.UploadID != first.Authority.UploadID {
		t.Fatalf("admission observation = %v, err = %v", observed, err)
	}
	g := queue.GuardedForTest(t, ownerID, "reconciler")
	recovered, found, err := f.ledger.FindAdmission(t.Context(), g, first.Authority)
	if err != nil || !found || recovered.Digest != first.Digest || !recovered.Accepted.Equal(first.Accepted) {
		t.Fatalf("recovery = %v, %v, %v", recovered, found, err)
	}
	if _, found, err := f.ledger.FindAdmission(t.Context(), g, proposed.Authority); err != nil || found {
		t.Fatalf("recovery for another handle = %v, %v", found, err)
	}
	proposed.Digest = "different-digest"
	if _, err := f.ledger.BindAdmission(t.Context(), a, proposed); !errors.Is(err, ErrConflict) {
		t.Fatalf("conflicting digest = %v", err)
	}
	if later, _ := f.row(t, contentPath); !later.Equal(version) || f.meter.counts["write"] != 1 {
		t.Fatal("replay rewrote the admission")
	}
}

func TestBindingUsesPythonPrivacyKey(t *testing.T) {
	t.Parallel()
	f := setup(t)
	receipt := f.receipt()
	a := queue.AdmittingForTest(t, ownerID)
	rawUIDPath := privacyCollection + "/" + ownerID

	f.put(t, rawUIDPath, privacyFields(7, "", "22222222222222222222222222222222"))
	f.put(t, privacyPath, privacyFields(8, "purging", "33333333333333333333333333333333"))
	if _, err := f.ledger.BindAdmission(t.Context(), a, receipt); !errors.Is(err, ErrPrivacy) {
		t.Fatalf("stale admission under Python privacy key = %v", err)
	}
	if f.bench.Exists(t, contentPath) {
		t.Fatal("stale admission created a ledger row")
	}

	f.put(t, rawUIDPath, privacyFields(8, "purging", "44444444444444444444444444444444"))
	f.put(t, privacyPath, privacyFields(8, "", "55555555555555555555555555555555"))
	receipt.Authority.PrivacyGeneration = 8
	if _, err := f.ledger.BindAdmission(t.Context(), a, receipt); err != nil {
		t.Fatalf("current admission under Python privacy key = %v", err)
	}
}

func TestBindingRefusesErasedAuthorities(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name   string
		path   string
		fields map[string]any
		err    error
	}{
		{"account", "account_deletions/" + ownerID, map[string]any{"wipe_status": "completed"}, docstore.ErrOwnerDeleting},
		{"malformed_marker", "account_deletions/" + ownerID, map[string]any{}, docstore.ErrOwnerDeleting},
		{"generation", privacyPath, privacyFields(8, "", "11111111111111111111111111111111"), ErrPrivacy},
		{"purging", privacyPath, privacyFields(7, "purging", "11111111111111111111111111111111"), ErrPrivacy},
		{"blocked", privacyPath, privacyFields(7, "blocked", "11111111111111111111111111111111"), ErrPrivacy},
		{"memo_blocked", privacyPath, privacyFields(7, "memo_blocked", "11111111111111111111111111111111"), ErrPrivacy},
		{"invalid_token", privacyPath, privacyFields(7, "", "malformed"), ErrPrivacy},
		{"global_frozen", globalEpochPath, epochFields(true), ErrPrivacy},
		{"global_invalid", globalEpochPath, map[string]any{"frozen": false}, ErrPrivacy},
		{"target", deletedPath, map[string]any{}, ErrPrivacy},
		{"source", "users/" + ownerID + "/" + tombstones + "/source", map[string]any{}, ErrPrivacy},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			f := setup(t)
			f.put(t, test.path, test.fields)
			r := f.receipt()
			a := queue.AdmittingForTest(t, ownerID)
			if _, err := f.ledger.BindAdmission(t.Context(), a, r); !errors.Is(err, test.err) {
				t.Fatalf("bind error = %v, want %v", err, test.err)
			}
			if err := f.ledger.CheckExternal(t.Context(), a, r.Authority); !errors.Is(err, test.err) {
				t.Fatalf("external check error = %v, want %v", err, test.err)
			}
			g := queue.GuardedForTest(t, ownerID, "paid")
			if err := f.ledger.CheckPaid(t.Context(), g, r.Authority); !errors.Is(err, test.err) {
				t.Fatalf("paid check error = %v, want %v", err, test.err)
			}
			if f.bench.Exists(t, contentPath) || f.meter.counts["write"] != 0 {
				t.Fatal("refused binding wrote a ledger")
			}
		})
	}
}

type exhaustedPolicy struct{}

func (exhaustedPolicy) Funding(context.Context, queue.Admitting, batch.Authority) (rules.AdmissionInput, error) {
	return rules.AdmissionInput{Exhausted: true, EntitlementGeneration: 8}, nil
}

func TestFreshAdmissionRequiresAuthoritativeFunding(t *testing.T) {
	t.Parallel()
	f := setup(t)
	a := queue.AdmittingForTest(t, ownerID)
	if _, err := f.ledger.ObserveAdmission(t.Context(), a, f.receipt().Authority); !errors.Is(err, ErrAdmissionPolicy) {
		t.Fatalf("missing funding policy = %v", err)
	}
	f.ledger.config.AdmissionPolicy = exhaustedPolicy{}
	facts, err := f.ledger.ObserveAdmission(t.Context(), a, f.receipt().Authority)
	if err != nil || !facts.Exhausted || facts.EntitlementGeneration != 8 || facts.Existing != nil {
		t.Fatalf("funding = %v, %v", facts, err)
	}
	if f.bench.Exists(t, contentPath) || f.meter.counts["write"] != 0 {
		t.Fatal("funding observation wrote a content row")
	}
}

func TestBindingPreservesLegacyClaimAndChecksTenant(t *testing.T) {
	t.Parallel()
	f := setup(t)
	r := f.receipt()
	if _, err := f.ledger.BindAdmission(t.Context(), queue.AdmittingForTest(t, "other"), r); !errors.Is(err, docstore.ErrOwnerMismatch) {
		t.Fatalf("mismatched tenant = %v", err)
	}
	f.put(t, contentPath, map[string]any{"job_id": "legacy", "status": "processing"})
	a := queue.AdmittingForTest(t, ownerID)
	if _, err := f.ledger.BindAdmission(t.Context(), a, r); !errors.Is(err, ErrConflict) {
		t.Fatalf("legacy claim = %v", err)
	}
	_, row := f.row(t, contentPath)
	if row["job_id"] != "legacy" || f.meter.counts["write"] != 0 {
		t.Fatal("legacy claim overwritten")
	}
}

func TestHandBackCarriesHeadAndFencesOldAdmission(t *testing.T) {
	t.Parallel()
	f := setup(t)
	a := queue.AdmittingForTest(t, ownerID)
	head := rules.Head{
		Sequence: 9, Tail: "late-tail", ProjectedSequence: 9,
		Watermark: &rules.Position{CaptureAt: 42.125, SegmentID: "high-water"},
	}
	if err := f.ledger.HandBack(t.Context(), a, f.owner, head); err != nil {
		t.Fatal(err)
	}
	version, fields := f.row(t, f.pin)
	watermark, ok := fields["watermark"].(map[string]any)
	if fields["batch_engine"] != "python" || fields["batch_engine_epoch"] != int64(6) ||
		fields["log_sequence"] != int64(9) || fields["log_tail"] != "late-tail" ||
		fields["projection_watermark"] != "late-tail" || fields["revision"] != int64(4) ||
		fields["preserved"] != true || !ok || watermark["capture_at"] != 42.125 ||
		watermark["segment_id"] != "high-water" {
		t.Fatal("Python head did not preserve ordering or unrelated fields")
	}
	if err := f.ledger.HandBack(t.Context(), a, f.owner, head); err != nil {
		t.Fatal(err)
	}
	if _, err := f.ledger.BindAdmission(t.Context(), a, f.receipt()); !errors.Is(err, ErrPin) {
		t.Fatalf("admission under handed-back pin = %v", err)
	}
	if later, _ := f.row(t, f.pin); !later.Equal(version) || f.bench.Exists(t, contentPath) {
		t.Fatal("hand-back replay or stale bind wrote")
	}
}
