package shadow

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type memoryPorts struct {
	rows          []LedgerRow
	jobs          map[string]PythonJob
	results       map[string]PythonResult
	tail          string
	sequence      int64
	deleting      bool
	deleteOnJobs  bool
	deletionReads int
	cursors       map[string]time.Time
	admissions    map[string]map[string]AdmissionOutcome
	usage         map[string]float64
	observed      []string
	scans         []time.Time
	erased        []string
	admitReads    int
	sinkError     error
	failContent   string
}

func (m *memoryPorts) Ledger(_ context.Context, a queue.Admitting, owner string, after time.Time, limit int) ([]LedgerRow, error) {
	if err := checkScope(a, owner); err != nil {
		return nil, err
	}
	m.scans = append(m.scans, after)
	var selected []LedgerRow
	for _, row := range m.rows {
		if row.CreatedAt.After(after) {
			selected = append(selected, row)
		}
	}
	return selected[:min(limit, len(selected))], nil
}

func (m *memoryPorts) Jobs(_ context.Context, a queue.Admitting, segments []string) ([]PythonJob, error) {
	if m.deleteOnJobs {
		m.deleting = true
	}
	if len(segments) > maxLookup {
		return nil, errors.New("oversize jobs lookup")
	}
	jobs := make([]PythonJob, 0, len(segments))
	for _, id := range segments {
		jobs = append(jobs, m.jobs[id])
	}
	return jobs, a.Err()
}

func (m *memoryPorts) Results(_ context.Context, a queue.Admitting, segments []string) ([]PythonResult, error) {
	results := make([]PythonResult, 0, len(segments))
	for _, id := range segments {
		results = append(results, m.results[id])
	}
	return results, a.Err()
}

func (m *memoryPorts) OwnerTail(_ context.Context, a queue.Admitting, owner string) (string, int64, error) {
	return m.tail, m.sequence, checkScope(a, owner)
}

func (m *memoryPorts) Deleting(_ context.Context, a queue.Admitting, owner string) (bool, error) {
	m.deletionReads++
	return m.deleting, checkScope(a, owner)
}

func (m *memoryPorts) Cursor(_ context.Context, a queue.Admitting, owner string) (time.Time, error) {
	return m.cursors[owner], checkScope(a, owner)
}

func (m *memoryPorts) SetCursor(_ context.Context, a queue.Admitting, owner string, at time.Time) error {
	m.cursors[owner] = at
	return checkScope(a, owner)
}

func (m *memoryPorts) RecordAdmission(_ context.Context, a queue.Admitting, owner string, row LedgerRow, unit string, outcome AdmissionOutcome) error {
	if m.sinkError != nil && (m.failContent == "" || row.ContentKey == m.failContent) {
		return m.sinkError
	}
	if unit != "" {
		if m.admissions[owner] == nil {
			m.admissions[owner] = make(map[string]AdmissionOutcome)
		}
		m.admissions[owner][unit] = outcome
	}
	if row.UsageCommittedSeconds != nil {
		m.usage[row.ContentKey] = *row.UsageCommittedSeconds
	}
	return checkScope(a, owner)
}

func (m *memoryPorts) RecordPython(_ context.Context, a queue.Admitting, owner string, _ []PythonJob, results []PythonResult) error {
	for _, result := range results {
		m.observed = append(m.observed, result.SegmentID)
	}
	return checkScope(a, owner)
}

func (m *memoryPorts) EraseOwner(_ context.Context, a queue.Admitting, owner string) error {
	m.erased = append(m.erased, owner)
	delete(m.admissions, owner)
	delete(m.cursors, owner)
	return checkScope(a, owner)
}

func (m *memoryPorts) Admissible(_ context.Context, a queue.Admitting, owner string) (batchunit.AccountFunding, error) {
	m.admitReads++
	return batchunit.AccountFunding{}, checkScope(a, owner)
}

func (*memoryPorts) Runnable(_ context.Context, g queue.Guarded, _ string) (batchunit.AccountFunding, error) {
	return batchunit.AccountFunding{}, g.Err()
}

func (*memoryPorts) Admitted(bool)    {}
func (*memoryPorts) Transcribed(bool) {}

func checkScope(a queue.Admitting, owner string) error {
	if a.Tenant() != owner {
		return errors.New("wrong tenant scope")
	}
	return a.Err()
}

type counter int

func (b *counter) Take(n int) bool {
	if int(*b) < n {
		return false
	}
	*b -= counter(n)
	return true
}

func openTestService(t *testing.T) (*Service, *memoryPorts, time.Time) {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), batchunit.Declaration())
	now := time.Date(2026, time.December, 4, 0, 0, 0, 0, time.UTC)
	mem := &memoryPorts{
		jobs: make(map[string]PythonJob), results: make(map[string]PythonResult), cursors: make(map[string]time.Time),
		admissions: make(map[string]map[string]AdmissionOutcome), usage: make(map[string]float64),
	}
	budget := counter(20_000)
	return &Service{
		Queue: h.Store, Python: mem, Sink: mem, Clock: clock.Fixed{T: now}, Budget: &budget,
		Units:  &batchunit.Service{Queue: h.Store, Accounts: mem, Observer: mem, Keys: Key},
		Config: Config{Cohort: []string{"owner"}, Namespace: "batch_pipeline_dev", MaxUnitsPerPass: 200},
	}, mem, now
}

func rowAt(at time.Time, ids ...string) LedgerRow {
	return LedgerRow{ContentKey: "upload", CreatedAt: at, Protocol: batchProtocol, Namespace: "batch_pipeline_dev", SegmentIDs: ids}
}

func TestIngestReplaysAndFindsLateRowsWithinCursorOverlap(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "first")}
	mem.jobs["first"] = validJob("first")
	pass, err := svc.IngestPass(t.Context())
	if err != nil || pass.Admitted != 1 || !mem.cursors["owner"].Equal(now) {
		t.Fatalf("first ingest = %+v, %v, cursor %v", pass, err, mem.cursors["owner"])
	}
	mem.jobs["late"] = validJob("late")
	mem.rows = []LedgerRow{rowAt(now.Add(-2*time.Minute), "late"), rowAt(now, "first")}
	// A full page keeps its last timestamp for the continuation.
	pass, err = svc.IngestPass(t.Context())
	if err != nil || pass.Admitted != 1 || !mem.scans[1].Equal(now.Add(-overlap)) {
		t.Fatalf("overlap ingest = %+v, %v, scan %v", pass, err, mem.scans[1])
	}
	pass, err = svc.IngestPass(t.Context())
	if err != nil || pass.Replayed != 1 || mem.admitReads != 2 || !mem.cursors["owner"].Equal(now) {
		t.Fatalf("replay = %+v, %v, account reads %d", pass, err, mem.admitReads)
	}
	job, err := svc.Queue.Get(t.Context(), Key("owner", "first"))
	if err != nil || job.Subject != "first" || !job.Ordered {
		t.Fatalf("stored job = %+v, %v", job, err)
	}
}

func TestIngestKeepsCursorUntilAdmissionIsRecorded(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "seg")}
	mem.jobs["seg"] = validJob("seg")
	mem.sinkError = errors.New("sink unavailable")
	if _, err := svc.IngestPass(t.Context()); !errors.Is(err, mem.sinkError) || !mem.cursors["owner"].IsZero() {
		t.Fatalf("first ingest error %v, cursor %v", err, mem.cursors["owner"])
	}
	mem.sinkError = nil
	pass, err := svc.IngestPass(t.Context())
	if err != nil || pass.Replayed != 1 || !mem.cursors["owner"].Equal(now) || mem.admitReads != 1 {
		t.Fatalf("retried ingest = %+v, %v, cursor %v, account reads %d", pass, err, mem.cursors["owner"], mem.admitReads)
	}
}

func TestIngestRecordsIncompleteAndRefusesForeignJobs(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "missing", "foreign", "valid")}
	foreign := validJob("foreign")
	foreign.OwnerID = "another-owner"
	mem.jobs["foreign"] = foreign
	mem.jobs["valid"] = validJob("valid")
	pass, err := svc.IngestPass(t.Context())
	if err != nil || pass.Admitted != 1 || pass.Incomplete != 2 {
		t.Fatalf("ingest = %+v, %v", pass, err)
	}
	want := map[string]AdmissionOutcome{"missing": InputIncomplete, "foreign": InputIncomplete, "valid": Admitted}
	if !maps.Equal(mem.admissions["owner"], want) {
		t.Fatalf("admissions = %v", mem.admissions)
	}
}

func TestObserveResumesChainAtTwoHundredAndRefreshesUsage(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "seg-201")}
	mem.jobs["seg-201"] = validJob("seg-201")
	if _, err := svc.IngestPass(t.Context()); err != nil {
		t.Fatal(err)
	}
	var prev string
	for i := 1; i <= 201; i++ {
		id := fmt.Sprintf("seg-%d", i)
		mem.results[id] = PythonResult{Exists: true, SegmentID: id, PreviousSegmentID: prev, LogSequence: int64(i)}
		prev = id
	}
	mem.tail, mem.sequence = prev, 201
	seconds := 1.25
	mem.rows[0].UsageCommittedSeconds = &seconds
	got := []int{}
	for range 3 {
		pass, err := svc.ObservePass(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		got = append(got, pass.Observed)
	}
	if !slices.Equal(got, []int{200, 1, 0}) || mem.observed[0] != "seg-201" || mem.observed[200] != "seg-1" || mem.usage["upload"] != seconds {
		t.Fatalf("observed counts %v, usage %v", got, mem.usage)
	}
	if !maps.Equal(mem.admissions["owner"], map[string]AdmissionOutcome{"seg-201": Admitted}) {
		t.Fatalf("usage refresh changed admissions: %v", mem.admissions["owner"])
	}
}

func TestBothPassesStopBeforeSpendingUnavailableReads(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "seg")}
	mem.jobs["seg"] = validJob("seg")
	budget := counter(3)
	svc.Budget = &budget
	if _, err := svc.IngestPass(t.Context()); !errors.Is(err, ErrBudgetSpent) || mem.admitReads != 0 || !mem.cursors["owner"].IsZero() {
		t.Fatalf("ingest = %v, account reads %d, cursor %v", err, mem.admitReads, mem.cursors["owner"])
	}
	mem.tail, mem.sequence = "seg", 1
	budget = 2
	if _, err := svc.ObservePass(t.Context()); !errors.Is(err, ErrBudgetSpent) || len(mem.observed) != 0 {
		t.Fatalf("observe = %v, observed %v", err, mem.observed)
	}
}

func TestDeletingAndRemovedOwnersAreErased(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name     string
		deleting bool
		restart  bool
	}{
		{"deleting", true, false},
		{"removed between passes", false, false},
		{"removed before restart", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			svc, mem, now := openTestService(t)
			mem.rows = []LedgerRow{rowAt(now, "seg")}
			mem.jobs["seg"] = validJob("seg")
			if _, err := svc.IngestPass(t.Context()); err != nil {
				t.Fatal(err)
			}
			mem.deleting = tc.deleting
			if !tc.deleting {
				svc.Config.Cohort = nil
			}
			if tc.restart {
				svc.owners = nil
				svc.Config.PreviousCohort = []string{"owner"}
			}
			pass, err := svc.ObservePass(t.Context())
			if err != nil || len(mem.erased) != 1 || len(mem.admissions["owner"]) != 0 {
				t.Fatalf("erase = %+v, %v, erased %v, admissions %v", pass, err, mem.erased, mem.admissions)
			}
			if (tc.deleting && pass.Deleting != 1) || (!tc.deleting && pass.Removed != 1) {
				t.Fatalf("erase outcome = %+v", pass)
			}
			if _, err := svc.Queue.Get(t.Context(), Key("owner", "seg")); !errors.Is(err, queue.ErrAbsent) {
				t.Fatalf("erased job lookup = %v", err)
			}
			if err := svc.Queue.Tenant(t.Context(), "owner", func(*queue.Scope) error { return nil }); !errors.Is(err, queue.ErrErased) {
				t.Fatalf("tenant admission after erasure = %v", err)
			}
		})
	}
}

func TestIngestPagesAcrossTiedLedgerTimestamps(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "a"), rowAt(now, "b"), rowAt(now, "c")}
	for _, id := range []string{"a", "b", "c"} {
		mem.jobs[id] = validJob(id)
	}
	if pass, err := svc.IngestPass(t.Context()); err != nil || pass.Admitted != 0 || !mem.cursors["owner"].IsZero() {
		t.Fatalf("partial timestamp = %+v, %v, cursor %v", pass, err, mem.cursors["owner"])
	}
	if pass, err := svc.IngestPass(t.Context()); err != nil || pass.Admitted != 3 || !mem.cursors["owner"].Equal(now) {
		t.Fatalf("complete timestamp = %+v, %v, cursor %v", pass, err, mem.cursors["owner"])
	}
}

func TestIngestRetriesTheWholeTimestampGroupAfterFailure(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "a"), rowAt(now, "b"), rowAt(now, "c"), rowAt(now.Add(time.Second), "later")}
	for _, id := range []string{"a", "b", "c", "later"} {
		mem.jobs[id] = validJob(id)
	}
	svc.owners = map[string]*ownerProgress{"owner": {ingest: ledgerProgress{limit: 4}}}
	mem.rows[1].ContentKey = "upload-b"
	mem.sinkError, mem.failContent = errors.New("record interrupted"), mem.rows[1].ContentKey
	if _, err := svc.IngestPass(t.Context()); !errors.Is(err, mem.sinkError) || !mem.cursors["owner"].IsZero() {
		t.Fatalf("partial timestamp: err=%v, cursor=%v", err, mem.cursors["owner"])
	}
	mem.sinkError = nil
	if _, err := svc.IngestPass(t.Context()); err != nil || mem.admissions["owner"]["b"] == "" || mem.admissions["owner"]["c"] == "" {
		t.Fatalf("retry missed rows from the interrupted timestamp: %v", err)
	}
}

func TestObserveRetriesTheWholeTimestampGroupAfterFailure(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now), rowAt(now), rowAt(now.Add(time.Second))}
	seconds := 3.0
	for i := range mem.rows {
		mem.rows[i].ContentKey = fmt.Sprintf("upload-%d", i)
		mem.rows[i].UsageCommittedSeconds = &seconds
	}
	svc.owners = map[string]*ownerProgress{"owner": {usage: ledgerProgress{limit: 3}}}
	mem.sinkError, mem.failContent = errors.New("record interrupted"), mem.rows[1].ContentKey
	if _, err := svc.ObservePass(t.Context()); !errors.Is(err, mem.sinkError) {
		t.Fatalf("partial timestamp: %v", err)
	}
	mem.sinkError = nil
	if _, err := svc.ObservePass(t.Context()); err != nil || mem.usage[mem.rows[1].ContentKey] != seconds {
		t.Fatalf("retry missed usage from the interrupted timestamp: %v", err)
	}
}

func TestIngestDailyRescanRepairsOutOfOverlapRows(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now, "first")}
	mem.jobs["first"] = validJob("first")
	if _, err := svc.IngestPass(t.Context()); err != nil {
		t.Fatal(err)
	}
	mem.rows = append([]LedgerRow{rowAt(now.Add(-time.Hour), "late")}, mem.rows...)
	mem.jobs["late"] = validJob("late")
	svc.Clock = clock.Fixed{T: now.Add(rescanPeriod)}
	if pass, err := svc.IngestPass(t.Context()); err != nil || pass.Admitted != 1 || !mem.scans[1].Equal(now.Add(rescanPeriod-lookback)) {
		t.Fatalf("daily rescan = %+v, %v, scans %v", pass, err, mem.scans)
	}
}

func TestObserveSharesItsLimitAcrossOwnersAndCompletesFullWalks(t *testing.T) {
	t.Parallel()
	svc, mem, _ := openTestService(t)
	svc.Config.Cohort = []string{"first", "second"}
	svc.Config.MaxUnitsPerPass = 2
	mem.tail, mem.sequence = "b", 2
	mem.results["b"] = PythonResult{Exists: true, SegmentID: "b", PreviousSegmentID: "a", LogSequence: 2}
	mem.results["a"] = PythonResult{Exists: true, SegmentID: "a", LogSequence: 1}
	for i, want := range []int{2, 2, 0} {
		pass, err := svc.ObservePass(t.Context())
		if err != nil || pass.Observed != want {
			t.Fatalf("pass %d = %+v, %v, want %d observed links", i, pass, err, want)
		}
	}
}

func TestObserveRechecksDeletionAfterReadingJobs(t *testing.T) {
	t.Parallel()
	svc, mem, _ := openTestService(t)
	mem.tail, mem.sequence = "seg", 1
	mem.results["seg"] = PythonResult{Exists: true, SegmentID: "seg", LogSequence: 1}
	mem.deleteOnJobs = true
	// The cap first covers the initial marker, tail, result and job. With no
	// read left for the recheck, the result cannot be persisted.
	budget := counter(4)
	svc.Budget = &budget
	if _, err := svc.ObservePass(t.Context()); !errors.Is(err, ErrBudgetSpent) || len(mem.observed) != 0 || len(mem.erased) != 0 {
		t.Fatalf("unfunded recheck wrote or erased evidence: %v", err)
	}

	// Repeat the same race with a funded recheck.
	mem.deleting = false
	budget = 4 // The unfinished walk already has the tail.
	pass, err := svc.ObservePass(t.Context())
	if err != nil || pass.Deleting != 1 || pass.Observed != 0 || len(mem.observed) != 0 || !slices.Equal(mem.erased, []string{"owner"}) {
		t.Fatalf("deletion pass = %+v, %v, writes %v, erased %v", pass, err, mem.observed, mem.erased)
	}
	if err := svc.Queue.Tenant(t.Context(), "owner", func(*queue.Scope) error { return nil }); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("tenant admission after erasure = %v", err)
	}
}

func TestPollSharesDeletionCheckAndKeepsLedgerCursors(t *testing.T) {
	t.Parallel()
	svc, mem, now := openTestService(t)
	mem.rows = []LedgerRow{rowAt(now.Add(-overlap))}
	seconds := 3.0
	mem.rows[0].UsageCommittedSeconds = &seconds
	if _, err := svc.Poll(t.Context()); err != nil || mem.deletionReads != 3 || mem.usage["upload"] != 3 {
		t.Fatalf("first poll read the initial marker and two evidence rechecks: reads %d, usage %v, error %v", mem.deletionReads, mem.usage, err)
	}

	for i := 1; i <= 3; i++ {
		svc.Clock = clock.Fixed{T: now.Add(time.Duration(i) * overlap)}
		if _, err := svc.Poll(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	if mem.deletionReads != 6 || len(mem.scans) != 8 || mem.scans[3].Before(mem.rows[0].CreatedAt) || mem.scans[6].Before(now) {
		t.Fatalf("idle polls repeated marker/settled ledger reads: markers %d, cursors %v", mem.deletionReads, mem.scans)
	}

	seconds = 4
	svc.Clock = clock.Fixed{T: now.Add(rescanPeriod)}
	if _, err := svc.Poll(t.Context()); err != nil || mem.usage["upload"] != 4 {
		t.Fatalf("daily repair missed in-place settlement: usage %v, error %v", mem.usage, err)
	}
}
