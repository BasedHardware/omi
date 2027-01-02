package sessionstore

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"math"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type externalTenant string

func (u externalTenant) Tenant() string { return string(u) }
func (externalTenant) Err() error       { return nil }

const externalUID externalTenant = "external-test"
const controlPath = "rollout_cohorts/_ramp"

type externalFixture struct {
	ExternalOwners
	db                           docstoretest.Bench
	owner, user, privacy, ledger string
	upload                       ExternalUpload
}

func newExternalFixture(t *testing.T) externalFixture {
	t.Helper()
	return externalFixtureWithDB(t, docstoretest.Open(t))
}

func externalFixtureWithDB(t *testing.T, db docstoretest.Bench) externalFixture {
	t.Helper()
	store, _ := testStore(t)
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(externalUID)))
	user := "users/" + string(externalUID)
	owners := ExternalOwners{
		Docs: db.Store, Sessions: store, Clock: clock.Fixed{T: time.Now().UTC().Truncate(time.Second)},
		Stage: "prod", ProtectedUID: "protected", AccountWriterEnabled: true,
	}
	f := externalFixture{
		ExternalOwners: owners,
		db:             db, owner: "batch_pipeline_prod_owners/" + hash, privacy: "batch_pipeline_privacy/" + hash,
		user: user, ledger: user + "/sync_content_ledger/",
		upload: ExternalUpload{ContentID: strings.Repeat("a", 64), OrdinaryWAL: true, BatchEnabled: true, SessionReady: true},
	}
	f.put(t, user, externalRow{"private_cloud_sync_enabled": true})
	f.ramp(t, 100)
	f.intake(t, true)
	return f
}

func (f externalFixture) intake(t *testing.T, open bool) {
	t.Helper()
	f.put(t, "rollout_cohorts/"+IntakeDocument, externalRow{"schema_version": 1, "environment": "prod", "open": open})
}

func (f externalFixture) put(t *testing.T, path string, row externalRow) {
	t.Helper()
	if _, err := f.db.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func (f externalFixture) get(t *testing.T, path string) externalRow {
	t.Helper()
	s, err := f.db.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return s.Data()
}

func (f externalFixture) ramp(t *testing.T, percent any) {
	t.Helper()
	f.put(t, controlPath, externalRow{"revision": 1, "schema_version": 1, "envs": externalRow{"prod": externalRow{
		"legacy_sync": "dark", "percents": externalRow{rampKey: percent, "batch-pipeline": 100, "legacy-sync": 100}}}})
}

func TestExternalEnrollmentSerializesFirstClaim(t *testing.T) {
	t.Parallel()
	f := newExternalFixture(t)
	f.put(t, f.owner, externalRow{"keep": "unrelated", "batch_engine": "python", "batch_engine_epoch": 4})
	f.put(t, f.privacy, externalRow{"generation": 7})
	var group sync.WaitGroup
	for range 3 {
		group.Go(func() {
			epoch, err := f.Enroll(t.Context(), externalUID, f.upload)
			if err != nil || epoch != 5 {
				t.Errorf("enroll = %d, %v", epoch, err)
			}
		})
	}
	group.Wait()
	owner, privacy := f.get(t, f.owner), f.get(t, f.privacy)
	if owner["keep"] != "unrelated" || owner["batch_engine"] != "to_go" || owner[externalFlag] != true ||
		owner["handoff_started_at"] == nil || privacy["go_batch_custody"] != true || privacy["generation"] != int64(7) {
		t.Fatalf("lost owner or privacy authority: %v %v", owner, privacy)
	}
	f.put(t, f.privacy, externalRow{"generation": 8})
	if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, queue.ErrState) {
		t.Fatalf("replay resurrected custody: %v", err)
	}
}

func TestExternalEnrollmentRefusesUnprovenAuthority(t *testing.T) {
	t.Parallel()
	f := newExternalFixture(t)
	refuse := func(t *testing.T, candidate externalFixture) {
		t.Helper()
		if epoch, err := candidate.Enroll(t.Context(), externalUID, candidate.upload); err == nil || epoch != 0 {
			t.Fatalf("unproven enrollment = %d, %v", epoch, err)
		}
	}
	for _, change := range []func(*externalFixture){
		func(c *externalFixture) { c.Stage = "dev" },
		func(c *externalFixture) { c.AccountWriterEnabled = false },
		func(c *externalFixture) { c.ProtectedUID = string(externalUID) },
		func(c *externalFixture) { c.upload.OrdinaryWAL = false },
		func(c *externalFixture) { c.upload.SessionReady = false },
		func(c *externalFixture) { c.upload.BatchEnabled = false },
		func(c *externalFixture) { c.upload.ContentID = "invalid" },
	} {
		candidate := f
		change(&candidate)
		refuse(t, candidate)
	}
	for _, v := range []any{0, nil, "100", false, 101, -1, math.NaN()} {
		f.ramp(t, v)
		refuse(t, f)
	}
	f.ramp(t, 100)
	for _, user := range []externalRow{{"byok": externalRow{"active": true}}, {"byok": nil}, {"migration_status": "pending"},
		{"private_cloud_sync_enabled": false}, {"data_protection_level": "e2ee"}} {
		f.put(t, f.user, user)
		refuse(t, f)
	}
	f.put(t, f.user, externalRow{"language": "en"})
	for _, privacy := range []externalRow{{"blocked": true}, {"purging": true}, {"go_deleting": true}, {"generation": -1}} {
		f.put(t, f.privacy, privacy)
		refuse(t, f)
	}
	f.put(t, f.privacy, externalRow{"generation": 1})
	for _, pin := range []externalRow{{"batch_engine": "python"}, {"batch_engine_epoch": 1}, {"batch_engine": "go", "batch_engine_epoch": 1},
		{"batch_engine": "to_python", "batch_engine_epoch": 1, externalFlag: true}, {"batch_engine": "python", "batch_engine_epoch": int64(math.MaxInt64 - 1)}} {
		f.put(t, f.owner, pin)
		refuse(t, f)
	}
	f.put(t, f.owner, externalRow{"keep": true})
	f.put(t, f.ledger+f.upload.ContentID, externalRow{})
	if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, ErrReceiptConflict) {
		t.Fatalf("prior receipt: %v", err)
	}
	f.db.Mark(t, string(externalUID), externalRow{"wipe_status": "pending"})
	if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion: %v", err)
	}
	if f.get(t, f.owner)["batch_engine"] != nil || f.get(t, f.privacy)["go_batch_custody"] != nil {
		t.Fatal("refusal wrote authority")
	}
}

func TestExternalEnrollmentUsesBothBuckets(t *testing.T) {
	t.Parallel()
	f := newExternalFixture(t)
	// Python cohort_bucket("external-test", "") = 4.1200567 and the
	// go-batch-bucket-percent salt places the same tenant at 69.5475658.
	for _, tc := range []struct {
		mode                   string
		batch, legacy, goBatch float64
		eligible               bool
	}{
		{"on", 100, 100, 100, false},
		{"dark", 4.12, 100, 100, false},
		{"dark", 100, 4.12, 100, false},
		{"dark", 100, 100, 69.54, false},
		{"dark", 4.13, 4.13, 69.55, true},
	} {
		f.put(t, controlPath, externalRow{"revision": 5, "schema_version": 1, "envs": externalRow{"prod": externalRow{
			"legacy_sync": tc.mode, "percents": externalRow{rampKey: tc.goBatch, "batch-pipeline": tc.batch, "legacy-sync": tc.legacy}}}})
		epoch, err := f.Enroll(t.Context(), externalUID, f.upload)
		if tc.eligible && (epoch != 1 || err != nil) || !tc.eligible && !errors.Is(err, queue.ErrState) {
			t.Fatalf("cohort %+v = %d, %v", tc, epoch, err)
		}
	}
}

func TestPinCohort(t *testing.T) {
	t.Parallel()
	for _, pct := range []any{0.0, -1.0, 101.0, math.NaN(), math.Inf(1), "100", nil, 100.0} {
		ramp := externalRow{"revision": int64(1), "schema_version": int64(1), "envs": externalRow{"prod": externalRow{
			"legacy_sync": "dark", "percents": externalRow{rampKey: pct, "legacy-sync": 100.0, "batch-pipeline": 100.0}}}}
		if (CheckExternalRamp(ramp, "owner", false) == nil) != (pct == 100.0) ||
			(CheckExternalRamp(ramp, "owner", true) == nil) != (pct == 0.0) {
			t.Fatalf("percent %v", pct)
		}
	}
}

func TestExternalIntakeOpenIsClosedUnlessExplicit(t *testing.T) {
	t.Parallel()
	good := externalRow{"schema_version": int64(1), "environment": "prod", "open": true}
	if !ExternalIntakeOpen(good) {
		t.Fatal("an explicit open document must open intake")
	}
	for name, doc := range map[string]externalRow{
		"absent":      nil,
		"empty":       {},
		"paused":      {"schema_version": int64(1), "environment": "prod", "open": false},
		"string":      {"schema_version": int64(1), "environment": "prod", "open": "true"},
		"other env":   {"schema_version": int64(1), "environment": "dev", "open": true},
		"no env":      {"schema_version": int64(1), "open": true},
		"no schema":   {"environment": "prod", "open": true},
		"new version": {"schema_version": int64(2), "environment": "prod", "open": true},
	} {
		if ExternalIntakeOpen(doc) {
			t.Errorf("%s must stay closed", name)
		}
	}
}

// The percentage decides only a first move; the pause alone stops an owner already in Go custody.
func TestExternalEnrollmentPercentIsFirstMoveOnly(t *testing.T) {
	t.Parallel()
	f := newExternalFixture(t)
	f.put(t, f.owner, externalRow{"batch_engine": "python", "batch_engine_epoch": 1})
	f.put(t, f.privacy, externalRow{"generation": 1})
	f.ramp(t, 0)
	if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, queue.ErrState) {
		t.Fatalf("zero percent enrolled a new owner: %v", err)
	}
	f.ramp(t, 100)
	epoch, err := f.Enroll(t.Context(), externalUID, f.upload)
	if err != nil || epoch != 2 {
		t.Fatalf("first move = %d, %v", epoch, err)
	}
	f.ramp(t, 0)
	if again, err := f.Enroll(t.Context(), externalUID, f.upload); err != nil || again != epoch {
		t.Fatalf("a lowered percent must not stop an enrolled owner: %d, %v", again, err)
	}
	for _, doc := range []externalRow{nil, {"schema_version": 1, "environment": "prod", "open": false}} {
		if doc == nil {
			if _, err := f.db.Raw.Doc("rollout_cohorts/" + IntakeDocument).Delete(t.Context()); err != nil {
				t.Fatal(err)
			}
		} else {
			f.put(t, "rollout_cohorts/"+IntakeDocument, doc)
		}
		if _, err := f.Enroll(t.Context(), externalUID, f.upload); !errors.Is(err, queue.ErrState) {
			t.Fatalf("paused intake admitted an enrolled owner: %v", err)
		}
	}
	if owner := f.get(t, f.owner); owner["batch_engine"] != "to_go" || owner["batch_engine_epoch"] != int64(2) {
		t.Fatalf("pause or percent moved the owner: %v", owner)
	}
}
