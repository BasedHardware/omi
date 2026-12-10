package telemetrystore_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-owner"

func testNow() time.Time { return time.Date(2026, 12, 10, 12, 0, 30, 250_000_000, time.UTC) }

// bench is one test's emulator project: the adapter under test, a raw client to arrange
// documents and a reader to inspect them.
type bench struct {
	docstoretest.Bench
	store  *telemetrystore.Store
	reader *docstore.Reader
}

func open(t *testing.T) bench {
	t.Helper()
	b := docstoretest.Open(t)
	project := strings.Split(b.Raw.Collection("x").Path, "/")[1]
	reader, err := docstore.OpenReader(t.Context(), docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		t.Fatalf("open reader: %v", err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	store, err := telemetrystore.New(b.Store, reader, clock.Fixed{T: testNow()})
	if err != nil {
		t.Fatalf("new store: %v", err)
	}
	return bench{Bench: b, store: store, reader: reader}
}

func callFor(t *testing.T, uid string) apix.Call {
	t.Helper()
	return apix.CallForTest(t, apix.TestCall{
		Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}, Unit: "telemetry", Method: "POST", Pattern: "/test",
	})
}

// seed writes a document without the fence, to arrange a test.
func (b bench) seed(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(context.Background(), fields); err != nil {
		t.Fatalf("seed %s: %v", path, err)
	}
}

// read returns a document's fields, or nil when it does not exist.
func (b bench) read(t *testing.T, path string) map[string]any {
	t.Helper()
	segments := strings.Split(path, "/")
	ref, err := docstore.Doc(segments[0], segments[1], segments[2:]...)
	if err != nil {
		t.Fatalf("path %s: %v", path, err)
	}
	snapshots, err := b.reader.Lookup(t.Context(), []docstore.Ref{ref})
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	if !snapshots[0].Exists {
		return nil
	}
	return snapshots[0].Fields
}

func decode(t *testing.T, raw []byte, dst any) {
	t.Helper()
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(dst); err != nil {
		t.Fatalf("decode: %v", err)
	}
}

type planStep struct {
	Owner   string `json:"owner"`
	Now     string `json:"now"`
	Payload any    `json:"payload"`
	Error   *struct {
		Status int    `json:"status"`
		Code   string `json:"code"`
	} `json:"error"`
	Plan *struct {
		Status         int                       `json:"status"`
		AcceptedCount  int                       `json:"accepted_count"`
		DuplicateCount int                       `json:"duplicate_count"`
		Written        map[string]map[string]any `json:"written"`
	} `json:"plan"`
}

// pathsOf maps a section of Python's written documents to the stored paths.
func pathsOf(section, stepOwner string, ids map[string]any) map[string]any {
	out := map[string]any{}
	for id, doc := range ids {
		switch section {
		case "dedup":
			out["client_telemetry_dedup/"+rules.DocID(telemetry.Digest, stepOwner, id)] = doc
		case "observations":
			out["client_telemetry_observations/"+rules.DocID(telemetry.Digest, stepOwner, id)] = doc
		case "attempts":
			out["client_telemetry_attempts/"+rules.DocID(telemetry.Digest, stepOwner, id)] = doc
		case "days":
			out["client_telemetry_days/"+id] = doc
		case "shards":
			out["client_telemetry_day_shards/"+id] = doc
		}
	}
	return out
}

// TestAcceptStoresWhatPythonStoresForEverySequence replays the batch sequences that
// gen_vectors.py recorded from plan_batch through the real transaction on the emulator:
// every step returns Python's counts or refusal, and every document Python wrote is in the
// store afterwards with exactly Python's fields.
func TestAcceptStoresWhatPythonStoresForEverySequence(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../api/telemetry/rules/testdata/batch_plans.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var vectors struct {
		Sequences []struct {
			Name  string     `json:"name"`
			Steps []planStep `json:"steps"`
		} `json:"sequences"`
	}
	decode(t, raw, &vectors)
	if len(vectors.Sequences) < 7 {
		t.Fatalf("only %d sequences", len(vectors.Sequences))
	}
	for _, sequence := range vectors.Sequences {
		t.Run(sequence.Name, func(t *testing.T) {
			t.Parallel()
			b := open(t)
			for index, step := range sequence.Steps {
				replayStep(t, b, index, step)
			}
		})
	}
}

func replayStep(t *testing.T, b bench, index int, step planStep) {
	t.Helper()
	now, err := time.Parse(time.RFC3339Nano, step.Now)
	if err != nil {
		t.Fatalf("step %d: now %q: %v", index, step.Now, err)
	}
	batch, refused := rules.ValidateBatch(step.Payload, now, telemetry.Digest)
	var result telemetry.BatchResult
	if refused == nil {
		result, err = b.store.Accept(t.Context(), callFor(t, step.Owner), batch, now)
		if err != nil && !errors.As(err, &refused) {
			t.Fatalf("step %d: %v", index, err)
		}
	}
	if step.Error != nil {
		if refused == nil || refused.Status != step.Error.Status || refused.Code != step.Error.Code {
			t.Fatalf("step %d: got %+v, Python gives %+v", index, refused, *step.Error)
		}
		return
	}
	if refused != nil {
		t.Fatalf("step %d: refused with %q, Python accepts", index, refused.Message)
	}
	status := 200
	if result.Conflict {
		status = 409
	}
	if status != step.Plan.Status || result.Accepted != step.Plan.AcceptedCount || result.Duplicate != step.Plan.DuplicateCount {
		t.Fatalf("step %d: %d accepted %d duplicate %d, Python gives %d %d %d", index, status, result.Accepted,
			result.Duplicate, step.Plan.Status, step.Plan.AcceptedCount, step.Plan.DuplicateCount)
	}
	want := map[string]any{"client_telemetry_rate/" + rules.DocID(telemetry.Digest, step.Owner): step.Plan.Written["rate"]}
	for section, ids := range step.Plan.Written {
		for path, doc := range pathsOf(section, step.Owner, ids) {
			want[path] = doc
		}
	}
	for path, doc := range want {
		stored := b.read(t, path)
		if stored == nil {
			t.Fatalf("step %d: %s was not written", index, path)
		}
		if got, expected := rules.CanonicalJSON(stored), rules.CanonicalJSON(doc); got != expected {
			t.Fatalf("step %d: %s\n got %s\nwant %s", index, path, got, expected)
		}
	}
}

func batchOf(t *testing.T, family string, attributes map[string]any) rules.Batch {
	t.Helper()
	payload := map[string]any{
		"schema_version": json.Number("1"), "batch_id": "6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c01",
		"observations": []any{map[string]any{
			"event_id": "6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c02", "occurred_at": "2026-12-10T12:00:00Z", "platform": "ios",
			"channel": "production", "family": family, "attributes": attributes,
		}},
	}
	batch, refused := rules.ValidateBatch(payload, testNow(), telemetry.Digest)
	if refused != nil {
		t.Fatalf("fixture batch refused: %s", refused.Message)
	}
	return batch
}

func conversationBatch(t *testing.T) rules.Batch {
	t.Helper()
	return batchOf(t, "conversation_processing", map[string]any{
		"operation_id": "6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c03", "outcome": "completed", "latency_ms": json.Number("1200"),
	})
}

func deleting(t *testing.T, b bench, uid string) {
	t.Helper()
	b.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
}

// TestAcceptRefusesAnOwnerBeingDeletedAndWritesNothing is departure D1 for the batch route:
// with a blocking deletion marker the transaction returns the store's refusal, which the
// shell answers with the gate response, and no telemetry document exists afterwards.
func TestAcceptRefusesAnOwnerBeingDeletedAndWritesNothing(t *testing.T) {
	t.Parallel()
	b := open(t)
	deleting(t, b, owner)
	_, err := b.store.Accept(t.Context(), callFor(t, owner), conversationBatch(t), testNow())
	if !errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, telemetry.ErrUnavailable) {
		t.Fatalf("got %v, want the store's owner-deleting refusal unchanged", err)
	}
	for _, path := range []string{
		"client_telemetry_rate/" + rules.DocID(telemetry.Digest, owner), "client_telemetry_days/2026-12-10",
		"client_telemetry_dedup/" + rules.DocID(telemetry.Digest, owner, "6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c02"),
	} {
		if b.Exists(t, path) {
			t.Errorf("%s was written for an owner being deleted", path)
		}
	}
}

// TestSignalHoursCountAnOwnerOncePerHour checks the signal side of the batch transaction:
// a device signal adds one to its hour in the owner's shard of the day and records the
// owner's membership; the same signal from the same owner in the same hour adds nothing.
func TestSignalHoursCountAnOwnerOncePerHour(t *testing.T) {
	t.Parallel()
	b := open(t)
	send := func(eventID string) {
		batch := batchOf(t, "device_signal", map[string]any{"event": "local_wal_stuck", "over_age": true})
		batch.Observations[0].EventID = eventID
		if _, err := b.store.Accept(t.Context(), callFor(t, owner), batch, testNow()); err != nil {
			t.Fatalf("accept: %v", err)
		}
	}
	send("6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c10")
	send("6f1e3f0a-58f4-4f5d-9a3f-2f4d3a1b7c11")
	hash := rules.DocID(telemetry.Digest, owner)
	hour := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	member := b.read(t, "client_telemetry_signal_memberships/"+hash+"-"+rules.SignalHour{Hour: hour}.HourID())
	if got := rules.CanonicalJSON(member["signals"]); got != `["local_wal_stuck","wal_backlog_age_24h"]` {
		t.Fatalf("membership signals: %s", got)
	}
	shard := b.read(t, "client_telemetry_signal_hour_shards/2026-12-10-"+strconv.Itoa(rules.SignalShard(hash)))
	hours, _ := shard["hours"].(map[string]any)
	if got := rules.CanonicalJSON(hours[rules.SignalHour{Hour: hour}.HourID()]); got != `{"local_wal_stuck":1,"wal_backlog_age_24h":1}` {
		t.Fatalf("hour counts after two batches: %s", got)
	}
}

// TestAggregatesAreReadBackThroughDaysAndRoster checks the read ports the aggregates route
// uses: an accepted batch is visible as a day with its series, the roster is unseeded
// while its collection is empty, and once it holds a document only actors enrolled in a
// known channel are classified.
func TestAggregatesAreReadBackThroughDaysAndRoster(t *testing.T) {
	t.Parallel()
	b := open(t)
	if _, err := b.store.Accept(t.Context(), callFor(t, owner), conversationBatch(t), testNow()); err != nil {
		t.Fatalf("accept: %v", err)
	}
	admin := apix.CallForTest(t, apix.TestCall{Principal: apix.Principal{Class: apix.AuthAdminKey}})
	days, err := b.store.Days(t.Context(), admin, []string{"2026-12-09", "2026-12-10"})
	if err != nil {
		t.Fatalf("days: %v", err)
	}
	day, ok := days["2026-12-10"]
	if !ok || len(days) != 1 || day.Summary.AcceptedObservations != 1 || len(day.Series) != 1 {
		t.Fatalf("days: got %d days, %+v", len(days), day.Summary)
	}
	if roster, err := b.store.Roster(t.Context(), admin, nil); err != nil || !roster.Seeded || len(roster.ChannelOf) != 0 {
		t.Fatalf("no actors: %+v, %v", roster, err)
	}
	if roster, err := b.store.Roster(t.Context(), admin, []string{"uid-test-a"}); err != nil || roster.Seeded {
		t.Fatalf("empty roster collection: %+v, %v", roster, err)
	}
	b.seed(t, "client_telemetry_channel_roster/uid-test-a", map[string]any{"owner": "uid-test-a", "channel": "beta"})
	b.seed(t, "client_telemetry_channel_roster/uid-test-c", map[string]any{"owner": "uid-test-c", "channel": "internal"})
	roster, err := b.store.Roster(t.Context(), admin, []string{"uid-test-a", "uid-test-b", "uid-test-c"})
	if err != nil || !roster.Seeded || rules.CanonicalJSON(roster.ChannelOf) != `{"uid-test-a":"beta"}` {
		t.Fatalf("seeded roster: %+v, %v", roster, err)
	}
}
