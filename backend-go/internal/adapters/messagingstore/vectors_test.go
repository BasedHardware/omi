package messagingstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The vectors in testdata/cleanup_vectors.json are read by both runtimes. Their `then` is
// written only by testdata/record_python.py, from Python's MessagingStore.cleanup on the
// Firestore emulator. This file seeds the same documents, runs the Go cleanup end to end
// (admission, real workers, the handler, this adapter, the emulator) with the same clock,
// and compares what survived and what was counted.

type vectorFile struct {
	Format       string   `json:"format"`
	PythonCommit string   `json:"python_commit"`
	Vectors      []vector `json:"vectors"`
}

type vector struct {
	ID            string       `json:"id"`
	Rules         []string     `json:"rules"`
	Departure     string       `json:"departure"`
	Now           time.Time    `json:"now"`
	RetentionDays int          `json:"retention_days"`
	Limit         int          `json:"limit"`
	Entry         *vectorEntry `json:"entry"`
	Given         []vectorDoc  `json:"given"`
	Then          *outcome     `json:"then"`
	ExpectGo      *outcome     `json:"expect_go"`
}

// vectorEntry runs the vector through the entry point's retention parsing; a nil Retention
// is an unset variable.
type vectorEntry struct {
	Retention *string `json:"retention"`
}

type vectorDoc struct {
	Path   string         `json:"path"`
	Fields map[string]any `json:"fields"`
}

type outcome struct {
	Error     string         `json:"error,omitempty"`
	Counts    map[string]int `json:"counts,omitempty"`
	Survivors []string       `json:"survivors"`
}

func (o outcome) String() string {
	return fmt.Sprintf("error=%q counts=%v survivors=%v", o.Error, o.Counts, o.Survivors)
}

// same compares a Go outcome with a recorded one. Python reports a refused retention as
// ValueError; Go reports it as a configuration error before any job exists.
func same(recorded, got outcome) bool {
	if recorded.Error != got.Error && (recorded.Error != "ValueError" || got.Error != configurationError) {
		return false
	}
	if !slices.Equal(recorded.Survivors, got.Survivors) {
		return false
	}
	for _, pass := range messagingmaint.Passes() {
		if recorded.Counts[string(pass)] != got.Counts[string(pass)] {
			return false
		}
	}
	return true
}

const configurationError = "configuration"

func loadVectors(t *testing.T) vectorFile {
	t.Helper()
	raw, err := os.ReadFile("testdata/cleanup_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var file vectorFile
	if err := json.Unmarshal(raw, &file); err != nil {
		t.Fatal(err)
	}
	if file.Format != "messaging-cleanup-vectors/v1" {
		t.Fatalf("vector format %q", file.Format)
	}
	return file
}

// decode turns the vectors' relative times into values: {"$now": s} and {"$cutoff": s} are
// s seconds from the vector's clock and from its retention cutoff.
func decode(value any, now, cutoff time.Time) any {
	fields, isMap := value.(map[string]any)
	if !isMap {
		return value
	}
	if len(fields) == 1 {
		if offset, ok := fields["$now"].(float64); ok {
			return now.Add(time.Duration(offset) * time.Second)
		}
		if offset, ok := fields["$cutoff"].(float64); ok {
			return cutoff.Add(time.Duration(offset) * time.Second)
		}
	}
	out := make(map[string]any, len(fields))
	for name, item := range fields {
		out[name] = decode(item, now, cutoff)
	}
	return out
}

// retentionOf applies the entry point's parsing when the vector has an entry.
func retentionOf(v vector) (rules.Retention, error) {
	if v.Entry == nil {
		return rules.NewRetention(v.RetentionDays)
	}
	if v.Entry.Retention == nil {
		return rules.ParseRetention("", false)
	}
	return rules.ParseRetention(*v.Entry.Retention, true)
}

// replay seeds a vector and runs the Go cleanup over it.
func replay(t *testing.T, v vector) outcome {
	t.Helper()
	b := docstoretest.Open(t)
	days := v.RetentionDays
	if v.Entry != nil {
		days = rules.DefaultDays
	}
	seedCutoff := v.Now.Add(-time.Duration(days) * 24 * time.Hour)
	for _, document := range v.Given {
		fields, isMap := decode(document.Fields, v.Now, seedCutoff).(map[string]any)
		if !isMap {
			t.Fatalf("vector document %s has no field map", document.Path)
		}
		seed(t, b, document.Path, fields)
	}
	retention, err := retentionOf(v)
	if err != nil {
		if !errors.Is(err, rules.ErrBelowFloor) && !errors.Is(err, rules.ErrNotANumber) {
			t.Fatalf("retention: %v", err)
		}
		return outcome{Error: configurationError, Survivors: documents(t, b)}
	}
	limit := v.Limit
	if limit == 0 {
		limit = 100
	}
	receipt := sweep(t, b, v.Now, retention, limit, 1)
	counts := map[string]int{}
	for _, pass := range messagingmaint.Passes() {
		counts[string(pass)] = receipt.Passes[pass].Removed
	}
	return outcome{Counts: counts, Survivors: documents(t, b)}
}

// sweep runs one tick's cleanup on real workers, with as many runners as asked, and
// returns its receipt.
func sweep(t *testing.T, b docstoretest.Bench, at time.Time, retention rules.Retention, limit, runners int) messagingmaint.Receipt {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy(), messagingmaint.Declaration(messagingstore.Causes()...))
	budget, err := rules.NewBudget(limit, 10*limit)
	if err != nil {
		t.Fatal(err)
	}
	adapter := messagingstore.Store{Docs: b.Store}
	service, err := messagingmaint.New(h.Store, adapter, clock.Fixed{T: at}, messagingmaint.Config{Retention: retention, Budget: budget})
	if err != nil {
		t.Fatal(err)
	}
	tick := messagingmaint.TickAt(at)
	for range runners {
		if _, err := service.Admit(context.Background(), tick); err != nil {
			t.Fatal(err)
		}
		h.Start(map[string]queue.Handler{messagingmaint.Kind: service})
	}
	job := h.Settled(messagingmaint.Key(tick))
	if job.Outcome == nil || *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("cleanup job: outcome %v reason %v reports %v", job.Outcome, job.Reason, h.Reports())
	}
	if job.Attempts != 1 {
		t.Fatalf("the tick was claimed %d times, want once", job.Attempts)
	}
	receipt, ok := messagingmaint.Stored(job.Checkpoint)
	if !ok {
		t.Fatalf("no receipt in checkpoint %s", job.Checkpoint)
	}
	return receipt
}

// Keep the Go safeguards independent of the captain-owned expect_go field.
func cleanupDepartures(t *testing.T, vectors []vector) map[string]outcome {
	t.Helper()
	want := map[string]outcome{
		"mm-d1-proof-owner-deleting": {
			Counts: map[string]int{"proofs": 1},
			Survivors: []string{"account_deletions/uid-test-b", "channel_link_proofs/proof-test-b",
				"users/uid-test-a", "users/uid-test-b", "users/uid-test-b/channel_link_proofs/proof-test-b"},
		},
		"mm-d1-waitlist-owner-deleting": {
			Counts: map[string]int{"waitlist": 1},
			Survivors: []string{"account_deletions/uid-test-b", "users/uid-test-a", "users/uid-test-b",
				"users/uid-test-b/channel_waitlist/imessage"},
		},
		"mm-d2-proof-without-uid": {
			Counts:    map[string]int{"proofs": 1, "waitlist": 1},
			Survivors: []string{"channel_link_proofs/proof-test-nouid", "users/uid-test-a"},
		},
		"mm-d4-kept-rows-at-the-head-of-the-order": {
			Counts:    map[string]int{"identities": 1},
			Survivors: []string{"channel_identities/identity-test-linked-1", "channel_identities/identity-test-linked-2", "users/uid-test-a"},
		},
		"mm-d8-waitlist-entry-outside-a-user-document": {
			Counts:    map[string]int{"waitlist": 1},
			Survivors: []string{"channel_waitlist/imessage", "teams/team-test-a/channel_waitlist/imessage", "users/uid-test-a"},
		},
	}
	seen := make(map[string]bool)
	for _, v := range vectors {
		if seen[v.ID] {
			t.Fatalf("duplicate vector %s", v.ID)
		}
		seen[v.ID] = true
		expected, declared := want[v.ID]
		if !declared {
			if v.Departure != "" || v.ExpectGo != nil {
				t.Fatalf("undeclared departure %s", v.ID)
			}
			continue
		}
		if v.Departure == "" || !strings.HasPrefix(v.ID, strings.ToLower(v.Departure)+"-") || !slices.Contains(v.Rules, v.Departure) {
			t.Fatalf("%s: invalid departure %q", v.ID, v.Departure)
		}
		if v.ExpectGo != nil && !same(expected, *v.ExpectGo) {
			t.Fatalf("%s: expect_go conflicts with safeguard %s", v.ID, expected)
		}
	}
	for id := range want {
		if !seen[id] {
			t.Fatalf("missing departure %s", id)
		}
	}
	return want
}

func TestCleanupMatchesPythonOnEveryVector(t *testing.T) {
	t.Parallel()
	file := loadVectors(t)
	if len(file.Vectors) < 12 {
		t.Fatalf("%d vectors, want at least 12", len(file.Vectors))
	}
	departures := cleanupDepartures(t, file.Vectors)
	var matched, unexplained, unrecorded atomic.Int32
	t.Run("vectors", func(t *testing.T) {
		t.Parallel()
		for _, v := range file.Vectors {
			t.Run(v.ID, func(t *testing.T) {
				t.Parallel()
				if v.Then == nil {
					unrecorded.Add(1)
					t.Fatalf("vector has no recorded Python outcome: run testdata/record_python.py")
				}
				got := replay(t, v)
				if want, ok := departures[v.ID]; ok {
					if same(*v.Then, got) {
						t.Fatalf("departure %s unexpectedly matches Python: %s", v.Departure, got)
					}
					if !same(want, got) {
						t.Fatalf("departure %s: got %s, want %s", v.Departure, got, want)
					}
					if v.ExpectGo == nil {
						unexplained.Add(1)
						return
					}
				} else if !same(*v.Then, got) {
					t.Fatalf("Go differs from Python: got %s, want %s", got, v.Then)
				}
				matched.Add(1)
			})
		}
	})
	t.Cleanup(func() {
		t.Logf("PARITY unit=scheduled-jobs vectors=%d matched=%d unexplained=%d unrecorded=%d python=%s",
			len(file.Vectors), matched.Load(), unexplained.Load(), unrecorded.Load(), file.PythonCommit)
	})
}

func TestTwoRunnersOneTickDeleteEachRowOnce(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	for i := range 6 {
		seedProof(t, b, fmt.Sprintf("proof-test-%d", i), "uid-test-a", now.Add(-time.Duration(i+1)*time.Minute))
		seedIdentity(t, b, fmt.Sprintf("identity-test-%d", i), cutoff.Add(-time.Duration(i+1)*time.Hour), nil)
		seedRow(t, b, fmt.Sprintf("identity-test-%d", i), "row-test-pending", "pending", nil)
		seed(t, b, fmt.Sprintf("users/uid-test-%d/channel_waitlist/imessage", i), map[string]any{"expires_at": now})
	}
	seedIdentity(t, b, "identity-test-known", now, map[string]any{"active": true, "uid": "uid-test-a"})
	for i := range 6 {
		seedRow(t, b, "identity-test-known", fmt.Sprintf("row-test-done-%d", i), "done", map[string]any{"done_at": cutoff.Add(-time.Duration(i) * time.Minute)})
	}
	retention, err := rules.NewRetention(30)
	if err != nil {
		t.Fatal(err)
	}
	receipt := sweep(t, b, now, retention, 100, 2)
	for _, pass := range messagingmaint.Passes() {
		if tally := receipt.Passes[pass]; tally.Removed != 6 || tally.Examined != 6 || !tally.Exhausted {
			t.Errorf("pass %s: %+v, want each of its 6 rows removed exactly once", pass, tally)
		}
	}
	if left := documents(t, b); !slices.Equal(left, []string{"channel_identities/identity-test-known"}) {
		t.Fatalf("documents left = %v", left)
	}
}
