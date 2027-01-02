package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"maps"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pythonbatch"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pythonbatch/pythonbatchtest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/shadowsink"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRecordedShadow(t *testing.T) {
	t.Parallel()
	for _, c := range pythonbatchtest.Cases(time.Now()) {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			runRecordedCase(t, c)
		})
	}
}

func runRecordedCase(t *testing.T, c pythonbatchtest.Case) {
	t.Helper()
	bench := docstoretest.Open(t)
	rt := recordedRuntime(t, bench, c.Owner)
	c.Seed(t, bench)
	expectedUpdates := emulatorUpdates(t, bench)
	if len(expectedUpdates) == 0 {
		t.Fatal("emulator snapshot missed the seeded documents")
	}

	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	ended, stop := startRecordedShadow(t, ctx, rt)
	switch c.Name {
	case "deletion-mid-run":
		waitRecorded(t, ctx, ended, "initial admission", func() bool {
			_, err := rt.store.Get(ctx, shadow.Key(c.Owner, c.SegmentIDs[0]))
			if err != nil && !errors.Is(err, queue.ErrAbsent) {
				t.Fatal(err)
			}
			return err == nil
		})
		assertEmulatorUpdates(t, bench, expectedUpdates)
		maps.Copy(expectedUpdates, c.Advance(t, bench))
		waitRecorded(t, ctx, ended, "queue and sink erasure", func() bool {
			return recordedOwnerErased(t, ctx, rt, c.Owner)
		})
	case "late-capture":
		waitRecordedUnits(t, ctx, ended, rt, c.Owner, c.SegmentIDs[:1])
		assertEmulatorUpdates(t, bench, expectedUpdates)
		maps.Copy(expectedUpdates, c.Advance(t, bench))
		waitRecordedUnits(t, ctx, ended, rt, c.Owner, c.SegmentIDs[1:])
	default:
		waitRecordedUnits(t, ctx, ended, rt, c.Owner, c.SegmentIDs)
	}
	waitRecordedEvidence(t, ctx, ended, rt, c)
	if c.Name != "deletion-mid-run" {
		waitRecordedAdmissions(t, ctx, ended, rt, c)
	}
	stop()
	assertEmulatorUpdates(t, bench, expectedUpdates)
	assertRecordedG3(t, rt.m)
	assertRecordedReport(t, rt, c)
}

func recordedRuntime(t *testing.T, bench docstoretest.Bench, owner string) runtime {
	t.Helper()
	db := disposableDatabaseConfig(t)
	database := db.databaseURL
	ctx := t.Context()
	// The bench project is isolated per test. The fixture namespace mirrors Python's
	// production-shaped documents and is confined to the loopback emulator.
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	emulator := os.Getenv(docstoretest.HostEnv)
	if emulator == "" || !strings.HasPrefix(project, "demo-") {
		t.Fatal("recorded shadow requires an emulator demo project")
	}
	cfg := config{
		databaseURL: database, testDatabase: db.testDatabase, firestoreProject: project, namespace: pythonbatchtest.Namespace,
		emulator: emulator, cohort: []string{owner}, ingest: true, poll: 2 * time.Second,
		retention: 14 * 24 * time.Hour, maxUnits: 200, readsPerHour: 20000, readsPerDay: 72000,
	}
	if err := run(ctx, "migrate", cfg, io.Discard, newMetrics()); err != nil {
		t.Fatal(err)
	}
	m, clk := newMetrics(), clock.System{}
	pool, err := openPool(ctx, database, m)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	store, err := queue.Open(ctx, database, queuePolicy(), shadowKinds(), nil, clk)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(store.Close)
	return runtime{
		config: cfg, store: store, sink: shadowsink.New(pool, clk), clock: clk, m: m,
		budget: &readBudget{pool: pool, clock: clk, hour: cfg.readsPerHour, day: cfg.readsPerDay, metrics: m},
	}
}

// Use the serve command's active composition, including its workers, metered Reader,
// shared poll budget and ingest/observe passes. Tests don't bind the daemon's fixed ports.
func startRecordedShadow(t *testing.T, ctx context.Context, rt runtime) (<-chan struct{}, func()) {
	t.Helper()
	active, cancel := context.WithCancel(ctx)
	started, ended := make(chan struct{}), make(chan struct{})
	var activeErr error
	go func() {
		activeErr = rt.runActive(active, t.Context(), started)
		close(ended)
	}()
	stop := sync.OnceFunc(func() {
		cancel()
		select {
		case <-ended:
			if activeErr != nil {
				t.Errorf("active shadow: %v", activeErr)
			}
		case <-time.After(20 * time.Second):
			t.Error("recorded shadow did not stop")
		}
	})
	t.Cleanup(stop)
	select {
	case <-started:
	case <-ended:
		t.Fatalf("recorded shadow stopped during startup: %v", activeErr)
	case <-ctx.Done():
		t.Fatalf("recorded shadow startup: %v", ctx.Err())
	}
	return ended, stop
}

func waitRecorded(t *testing.T, ctx context.Context, ended <-chan struct{}, stage string, ready func() bool) {
	t.Helper()
	tick := time.NewTicker(100 * time.Millisecond)
	defer tick.Stop()
	for !ready() {
		select {
		case <-ended:
			t.Fatalf("recorded shadow stopped before %s", stage)
		case <-ctx.Done():
			t.Fatalf("waiting for %s: %v", stage, ctx.Err())
		case <-tick.C:
		}
	}
}

func waitRecordedUnits(t *testing.T, ctx context.Context, ended <-chan struct{}, rt runtime, owner string, units []string) {
	t.Helper()
	waitRecorded(t, ctx, ended, "terminal queue outcomes", func() bool {
		for _, unit := range units {
			job, err := rt.store.Get(ctx, shadow.Key(owner, unit))
			if errors.Is(err, queue.ErrAbsent) {
				return false
			}
			if err != nil {
				t.Fatal(err)
			}
			if job.Outcome == nil {
				return false
			}
		}
		return true
	})
}

func waitRecordedAdmissions(t *testing.T, ctx context.Context, ended <-chan struct{}, rt runtime, c pythonbatchtest.Case) {
	t.Helper()
	// A worker can settle a unit before ingest writes its admission and usage
	// evidence. Let ingest finish or retry before taking the final snapshot.
	waitRecorded(t, ctx, ended, "recorded admission and ledger evidence", func() bool {
		var admissions int
		err := rt.budget.pool.QueryRow(ctx, "SELECT count(*) FROM shadow_units WHERE owner=$1", c.Owner).Scan(&admissions)
		if err != nil {
			t.Fatal(err)
		}
		return admissions == len(c.SegmentIDs)
	})
}

func waitRecordedEvidence(t *testing.T, ctx context.Context, ended <-chan struct{}, rt runtime, c pythonbatchtest.Case) {
	t.Helper()
	switch c.Name {
	case "replayed-content-id":
		// The initial ingest and result-chain observation each write one job observation.
		// A third proves another ingest saw the unchanged content receipt. Report must
		// still count just one queue outcome and one upload.
		waitRecorded(t, ctx, ended, "replayed content ID observation", func() bool {
			var reads int
			err := rt.budget.pool.QueryRow(ctx, "SELECT count(*) FROM python_observations WHERE owner=$1 AND job_exists", c.Owner).Scan(&reads)
			if err != nil {
				t.Fatal(err)
			}
			return reads >= 3
		})
	case "in-order", "out-of-order-completion", "late-capture":
		waitRecorded(t, ctx, ended, "Python result chain", func() bool {
			var observed int
			err := rt.budget.pool.QueryRow(ctx, "SELECT count(DISTINCT unit) FROM python_observations WHERE owner=$1 AND result_exists", c.Owner).Scan(&observed)
			if err != nil {
				t.Fatal(err)
			}
			return observed == len(c.SegmentIDs)
		})
		assertRecordedOrder(t, ctx, rt, c)
	case "quarantined", "missing-optional-field":
		assertRecordedQuarantine(t, ctx, rt, c)
	}
}

func assertRecordedOrder(t *testing.T, ctx context.Context, rt runtime, c pythonbatchtest.Case) {
	t.Helper()
	var goOrder, pythonOrder []string
	var late int
	err := rt.budget.pool.QueryRow(ctx, `
		SELECT
		  (SELECT array_agg(unit ORDER BY go_seq) FROM shadow_go_decisions WHERE owner=$1),
		  (SELECT array_agg(unit ORDER BY sequence) FROM (
		     SELECT unit, max(log_sequence) AS sequence FROM python_observations
		     WHERE owner=$1 AND result_exists GROUP BY unit
		   ) AS results),
		  (SELECT count(DISTINCT unit) FROM python_observations WHERE owner=$1 AND result_exists AND late)`, c.Owner).
		Scan(&goOrder, &pythonOrder, &late)
	if err != nil {
		t.Fatal(err)
	}
	wantLate := 0
	if c.Name == "late-capture" {
		wantLate = 1
	}
	if !slices.Equal(goOrder, c.SegmentIDs) || !slices.Equal(pythonOrder, c.SegmentIDs) || late != wantLate {
		t.Errorf("unexpected order or late-capture evidence (Go %d stored, Python %d observed, %d late, want %d late)",
			len(goOrder), len(pythonOrder), late, wantLate)
	}
}

func assertRecordedQuarantine(t *testing.T, ctx context.Context, rt runtime, c pythonbatchtest.Case) {
	t.Helper()
	job, err := rt.store.Get(ctx, shadow.Key(c.Owner, c.SegmentIDs[0]))
	if err != nil {
		t.Fatal(err)
	}
	if job.State != queue.StateParked || job.Reason == nil || *job.Reason != pythonbatch.CausePythonHeld {
		t.Errorf("quarantine did not park with python_held: state %s", job.State)
	}
	var heldSeconds *float64
	err = rt.budget.pool.QueryRow(ctx, `
		SELECT held_speech FROM python_observations WHERE owner=$1 AND job_exists
		ORDER BY update_time DESC, observation_seq DESC LIMIT 1`, c.Owner).Scan(&heldSeconds)
	if err != nil {
		t.Fatal(err)
	}
	if c.Name == "missing-optional-field" {
		if heldSeconds != nil {
			t.Error("missing held speech should remain SQL NULL")
		}
	} else if heldSeconds == nil || *heldSeconds != 0 {
		t.Error("measured zero held speech should be preserved")
	}
}

func recordedOwnerErased(t *testing.T, ctx context.Context, rt runtime, owner string) bool {
	t.Helper()
	var erased, evidence bool
	err := rt.budget.pool.QueryRow(ctx, `
		SELECT EXISTS (SELECT 1 FROM queue_erasure),
			EXISTS (SELECT 1 FROM queue_tenants WHERE uid=$1
				UNION ALL SELECT 1 FROM queue_jobs WHERE uid=$1
				UNION ALL SELECT 1 FROM shadow_units WHERE owner=$1
				UNION ALL SELECT 1 FROM shadow_go_decisions WHERE owner=$1
				UNION ALL SELECT 1 FROM python_observations WHERE owner=$1
				UNION ALL SELECT 1 FROM shadow_cursors WHERE owner=$1
				UNION ALL SELECT 1 FROM shadow_ledger WHERE owner=$1)`, owner).Scan(&erased, &evidence)
	if err != nil {
		t.Fatal(err)
	}
	return erased && !evidence
}

// Enumerate the entire emulator project, including subcollections below missing documents
// such as users/{owner}, so a new document outside a seeded collection also fails the test.
func emulatorUpdates(t *testing.T, bench docstoretest.Bench) map[string]time.Time {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	collections, err := bench.Raw.Collections(ctx).GetAll()
	if err != nil {
		t.Fatalf("list emulator root collections: %v", err)
	}
	updates := make(map[string]time.Time)
	for i := 0; i < len(collections); i++ {
		refs, err := collections[i].DocumentRefs(ctx).GetAll()
		if err != nil {
			t.Fatalf("list emulator document references: %v", err)
		}
		for _, ref := range refs {
			children, listErr := ref.Collections(ctx).GetAll()
			if listErr != nil {
				t.Fatalf("list emulator child collections: %v", listErr)
			}
			collections = append(collections, children...)
		}
		if len(refs) == 0 {
			continue
		}
		docs, err := bench.Raw.GetAll(ctx, refs)
		if err != nil {
			t.Fatalf("read emulator snapshots: %v", err)
		}
		for _, doc := range docs {
			if doc.Exists() {
				updates[doc.Ref.Path] = doc.UpdateTime
			}
		}
	}
	return updates
}

func assertEmulatorUpdates(t *testing.T, bench docstoretest.Bench, before map[string]time.Time) {
	t.Helper()
	after := emulatorUpdates(t, bench)
	var added, changed, removed int
	for path, updated := range after {
		if initial, ok := before[path]; !ok {
			added++
		} else if !updated.Equal(initial) {
			changed++
		}
	}
	for path := range before {
		if _, ok := after[path]; !ok {
			removed++
		}
	}
	if added+changed+removed != 0 {
		t.Errorf("shadow changed Firestore documents: added=%d updated=%d removed=%d", added, changed, removed)
	}
}

func assertRecordedG3(t *testing.T, m *metrics) {
	t.Helper()
	families, err := m.registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]bool{"firestore_read": true, "postgres": true}
	for _, family := range families {
		if family.GetName() != "omi_batch_shadow_external_calls_total" {
			continue
		}
		for _, sample := range family.GetMetric() {
			labels := sample.GetLabel()
			if len(labels) != 1 || labels[0].GetName() != "kind" {
				t.Errorf("unexpected G3 labels: %v", labels)
				continue
			}
			kind := labels[0].GetValue()
			if !want[kind] || sample.GetCounter().GetValue() <= 0 {
				t.Errorf("unexpected G3 counter for %q: %v", kind, sample.GetCounter().GetValue())
			}
			delete(want, kind)
		}
	}
	if len(want) != 0 {
		t.Errorf("missing G3 counters: %v", want)
	}
}

func assertRecordedReport(t *testing.T, rt runtime, c pythonbatchtest.Case) {
	t.Helper()
	var report bytes.Buffer
	if err := writeReport(t.Context(), &report, rt.sink); err != nil {
		t.Fatal(err)
	}
	var summary shadowsink.Summary
	if err := json.Unmarshal(report.Bytes(), &summary); err != nil {
		t.Fatal(err)
	}
	t.Logf("recorded verdict counts: %v, unmeasured: %v", summary.Verdicts, summary.Unmeasured)
	want := expectedRecordedVerdicts(c)
	if !maps.EqualFunc(summary.Verdicts, want, maps.Equal) {
		t.Errorf("verdicts = %v, want %v", summary.Verdicts, want)
	}
	if !slices.Equal(summary.Unmeasured, []string{"P5", "P6"}) {
		t.Errorf("unmeasured checks = %v, want P5 and P6", summary.Unmeasured)
	}
}

func expectedRecordedVerdicts(c pythonbatchtest.Case) map[string]map[string]int64 {
	units := int64(len(c.SegmentIDs))
	want := map[string]map[string]int64{
		"P1": {"match": units}, "P2": {"match": units}, "P3": {"match": 1}, "P4": {"pending": units},
	}
	switch c.Name {
	case "late-capture":
		want["P3"]["match"] = 2
	case "deletion-mid-run":
		// P6 is unmeasured in Report. The queue tombstone and empty shadow tables
		// are checked before reporting, and the erased case contributes no counts.
		for check := range want {
			want[check] = map[string]int64{}
		}
	case "quarantined", "missing-optional-field":
		want["P2"] = map[string]int64{c.Want: 1}
		want["P3"] = map[string]int64{"pending": 1}
	case "provider-two-attempts":
		want["P4"] = map[string]int64{c.Want: 1}
	case "zero-speech":
		want["P3"] = map[string]int64{c.Want: 1}
	}
	return want
}
