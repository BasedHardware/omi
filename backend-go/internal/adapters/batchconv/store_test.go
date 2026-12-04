package batchconv

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	testOwner   = "synthetic-owner"
	contentPath = "users/" + testOwner + "/sync_content_ledger/content"
)

type bench struct {
	db          docstoretest.Bench
	store       Store
	id          batch.EffectID
	privacyPath string
	meter       *meter
}

type meter struct{ counts map[string]int }

func (m *meter) ObserveWork(_ queue.Guarded, reading batch.Measurement) {
	m.counts[reading.Caller] += reading.Count
}

func (*meter) ObserveAdmission(queue.Admitting, batch.Measurement) {}

func fixture(t *testing.T) bench {
	t.Helper()
	db := docstoretest.Open(t)
	m := &meter{counts: make(map[string]int)}
	b := bench{
		db: db, meter: m, store: Store{Docs: db.Store, Codec: crypt.New("synthetic-fixture-key-only-0000000"),
			Clock: clock.Fixed{T: time.Unix(1700001400, 0).UTC()}, SummaryLane: "live", OwnerCollection: "batch_pipeline_dev_owners", LedgerCollection: "sync_content_ledger", Meter: m},
		id: batch.EffectID{Authority: batch.Authority{Owner: batch.Owner{ID: testOwner, Epoch: 5}, PrivacyGeneration: 3,
			UploadID: "upload", ContentID: "content"}, SegmentID: "unit", PartID: "0"},
	}
	sum := sha256.Sum256([]byte(testOwner))
	key := hex.EncodeToString(sum[:])
	b.privacyPath = "batch_pipeline_privacy/" + key
	b.put(t, "users/"+testOwner, map[string]any{"data_protection_level": "standard"})
	b.put(t, "batch_pipeline_privacy_global/epoch", map[string]any{"value": "synthetic-global-epoch", "seq": 0, "frozen": false})
	b.put(t, b.privacyPath, map[string]any{"generation": 3, "blocked": false, "purging": false, "memo_schema": 1,
		"memo_token": strings.Repeat("a", 32)})
	b.put(t, "batch_pipeline_dev_owners/"+key, map[string]any{"batch_engine": "go", "batch_engine_epoch": 5})
	b.put(t, contentPath, map[string]any{"engine": "go", "engine_epoch": 5, "privacy_generation": 3, "job_id": "upload",
		"status": "processing", "batch_go": map[string]any{"admission_digest": "admitted", "accepted_at": time.Unix(100, 0)}})
	return b
}

func (b *bench) put(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	_, err := b.db.Raw.Doc(path).Set(t.Context(), fields)
	if err != nil {
		t.Fatal(err)
	}
}

func logicalRow(path string) batch.ConversationRow {
	collection, id, _ := strings.Cut(path, "/")
	return batch.ConversationRow{Collection: collection, ID: id}
}

func (b *bench) group(fields map[string]json.RawMessage) batch.ConversationWriteGroup {
	return batch.ConversationWriteGroup{
		ID: b.id,
		Receipt: batch.AssignmentReceipt{
			EffectReceipt: batch.EffectReceipt{ID: b.id, Digest: "attempt-independent", ConversationID: "canonical", SpeechSeconds: 2.5},
			PartCount:     1, IncomingSegments: 3, SpeakerScope: "sync:synthetic", Disposition: batch.PartAssigned, Outputs: []batch.ProjectionOutput{{
				ConversationID: "canonical", Created: true, ContentRevision: 1, Language: "en",
				PlaybackRequired: true, EnrichmentRequired: true, Survivors: []batch.SurvivorInterval{{Start: 1, End: 3.5}},
			}},
		},
		Mutations: []batch.ConversationMutation{{Row: logicalRow("conversations/canonical"), Fields: fields}},
	}
}

func mutationFields() map[string]json.RawMessage {
	return map[string]json.RawMessage{"id": json.RawMessage(`"canonical"`),
		"data_protection_level": json.RawMessage(`"enhanced"`),
		"transcript_segments":   json.RawMessage(`[{"id":"a","text":"Synthetic words."}]`)}
}

func TestErasureAndTombstonesRefuseEntireGroup(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"account_marker", "generation", "target_tombstone", "source_tombstone", "global_freeze", "cancelled_upload"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			b := fixture(t)
			want := b.block(t, mode)
			group := b.group(mutationFields())
			group.Mutations = append(group.Mutations, batch.ConversationMutation{Row: logicalRow("sync_assignment/recent"),
				Fields: map[string]json.RawMessage{"entries": json.RawMessage(`[]`)}})
			g := queue.GuardedForTest(t, testOwner, "assign")
			_, err := b.store.ApplyWriteGroup(t.Context(), g, group)
			if !errors.Is(err, want) {
				t.Fatalf("write returned %v, want %v", err, want)
			}
			for _, path := range []string{"conversations/canonical", "sync_assignment/recent"} {
				if b.db.Exists(t, "users/"+testOwner+"/"+path) {
					t.Fatal("refused group committed a row")
				}
			}
			content, err := b.db.Raw.Doc(contentPath).Get(t.Context())
			if err != nil || value[map[string]any](content.Data(), "batch_go")["parts"] != nil {
				t.Fatal("refused group committed a receipt")
			}
		})
	}
}

func (b *bench) block(t *testing.T, mode string) error {
	t.Helper()
	switch mode {
	case "account_marker":
		b.db.Mark(t, testOwner, map[string]any{"wipe_status": "processing"})
		return docstore.ErrOwnerDeleting
	case "generation":
		b.put(t, b.privacyPath, map[string]any{"generation": 4, "blocked": false, "purging": false,
			"memo_schema": 1, "memo_token": strings.Repeat("a", 32)})
	case "target_tombstone", "source_tombstone":
		id := "canonical"
		if mode == "source_tombstone" {
			id = "old-source"
			b.id.Authority.ConversationIDs = []string{id}
		}
		b.put(t, "users/"+testOwner+"/deleted_conversations/"+id, map[string]any{"deleted": true})
		return ErrTombstone
	case "global_freeze":
		b.put(t, "batch_pipeline_privacy_global/epoch", map[string]any{"value": "synthetic-global-epoch", "seq": 1, "frozen": true})
	case "cancelled_upload":
		b.put(t, contentPath, map[string]any{"status": "owner_cancelled"})
	default:
		t.Fatal("unknown refusal")
	}
	return ErrPrivacy
}

func TestReplayLeavesUpdateTimesUnchanged(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	g := queue.GuardedForTest(t, testOwner, "assign")
	group := b.group(mutationFields())
	first, err := b.store.ApplyWriteGroup(t.Context(), g, group)
	if err != nil || !first.Changed {
		t.Fatalf("first apply changed=%t, err=%v", first.Changed, err)
	}
	paths := []string{contentPath, "users/" + testOwner + "/conversations/canonical"}
	before := revisions(t, b, paths)
	readback, found, err := b.store.ReadAssignment(t.Context(), g, group.ID)
	if err != nil || !found || readback.IncomingSegments != 3 || readback.SpeakerScope != "sync:synthetic" ||
		!slices.Equal(readback.ID.Authority.ConversationIDs, group.ID.Authority.ConversationIDs) {
		t.Fatalf("missing playback metadata on assignment replay: %+v, %v", readback, err)
	}
	got, err := b.store.ApplyWriteGroup(t.Context(), g, group)
	first.Changed = false
	if err != nil || !equalJSON(t, first, got) {
		t.Fatalf("replay mismatch, err=%v", err)
	}
	group.Receipt.Digest = "another"
	if _, err := b.store.ApplyWriteGroup(t.Context(), g, group); !errors.Is(err, ErrReplayConflict) {
		t.Fatalf("changed digest returned %v", err)
	}
	if !slices.Equal(before, revisions(t, b, paths)) {
		t.Fatal("part replay performed writes")
	}
}

func revisions(t *testing.T, b bench, paths []string) []time.Time {
	t.Helper()
	result := make([]time.Time, 0, len(paths))
	for _, path := range paths {
		doc, err := b.db.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		result = append(result, doc.UpdateTime)
	}
	return result
}

func TestAssignmentAttemptMetersDistinctPointReads(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	g := queue.GuardedForTest(t, testOwner, "assign")
	group := b.group(mutationFields())
	b.id.Authority.ConversationIDs = []string{"canonical", "canonical"}
	group.ID = b.id
	input := batch.AssignmentInput{
		Snapshot: batch.ProjectionSnapshot{Authority: b.id.Authority, Unit: batch.Unit{Key: batch.UnitKey{SegmentID: b.id.SegmentID}}},
		Part:     batch.ProjectionPartInput{ID: b.id.PartID, TargetConversationID: "canonical"},
	}
	docs := []batch.ConversationRow{logicalRow("conversations/canonical"), logicalRow("deleted_conversations/canonical"),
		logicalRow("sync_assignment/recent"), logicalRow("sync_assignment/2023-11-14"), logicalRow("capture_coverage/key")}
	assign := func(input batch.AssignmentInput) (batch.AssignmentPlan, error) {
		if len(input.ReadSet.Documents) == 0 {
			return batch.AssignmentPlan{PointReads: append(slices.Clone(docs), docs...)}, nil
		}
		if len(input.ReadSet.Documents) != len(docs) {
			return batch.AssignmentPlan{}, ErrPlan
		}
		return batch.AssignmentPlan{Group: group}, nil
	}
	result, err := b.store.AssignPart(t.Context(), g, input, assign)
	if err != nil || !result.Changed {
		t.Fatalf("assignment changed=%t, err=%v", result.Changed, err)
	}
	want := map[string]int{"utils.sync.assignment.load": 1, "utils.sync.assignment.tombstoned": 1,
		"utils.sync.assignment_index": 2, "database.capture_coverage.read": 1}
	for caller, expected := range want {
		if got := b.meter.counts[caller]; got != expected {
			t.Errorf("%s reads = %d, want %d", caller, got, expected)
		}
	}
}

func TestStalePointWitnessRollsBackWholeGroup(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	g := queue.GuardedForTest(t, testOwner, "assign")
	index := logicalRow("sync_assignment/recent")
	initial, err := b.store.ReadConversations(t.Context(), g, b.id.Authority, []batch.ConversationRow{index})
	if err != nil || len(initial) != 1 || initial[0].Revision != "" {
		t.Fatalf("get missing witness: %v", err)
	}
	b.put(t, "users/"+testOwner+"/sync_assignment/recent", map[string]any{"entries": []any{}})
	group := b.group(mutationFields())
	group.ReadSet.Documents = initial
	if _, err := b.store.ApplyWriteGroup(t.Context(), g, group); !errors.Is(err, batch.ErrProjectionConflict) {
		t.Fatalf("stale read returned %v", err)
	}
	if b.db.Exists(t, "users/"+testOwner+"/conversations/canonical") {
		t.Fatal("stale group committed the conversation")
	}
}

type pythonFixture struct {
	Name      string                                `json:"Name"`
	Seed      map[string]map[string]json.RawMessage `json:"Seed"`
	Expected  map[string]map[string]json.RawMessage `json:"Expected"`
	Mutations map[string]struct {
		Fields       map[string]json.RawMessage `json:"Fields"`
		RemoveFields []string                   `json:"RemoveFields"`
	} `json:"Mutations"`
	Outputs []string `json:"Outputs"`
}

func TestPythonAssignmentRowsMatchOnEmulator(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/python_rows.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []pythonFixture
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			b := fixture(t)
			for path, fields := range tc.Seed {
				row, err := firestoreFields(fields)
				if err != nil {
					t.Fatal(err)
				}
				b.put(t, "users/"+testOwner+"/"+path, row)
			}
			group := tc.group(b)
			g := queue.GuardedForTest(t, testOwner, "assign")
			result, err := b.store.ApplyWriteGroup(t.Context(), g, group)
			if err != nil || !result.Changed {
				t.Fatalf("apply changed=%t, err=%v", result.Changed, err)
			}
			for path, fields := range tc.Expected {
				b.assertPythonRow(t, path, fields)
			}
		})
	}
}

func (tc pythonFixture) group(b bench) batch.ConversationWriteGroup {
	group := b.group(nil)
	group.Receipt.ConversationID = tc.Outputs[0]
	group.Receipt.Outputs = nil
	for _, id := range tc.Outputs {
		_, exists := tc.Seed["conversations/"+id]
		group.Receipt.Outputs = append(group.Receipt.Outputs, batch.ProjectionOutput{ConversationID: id, Created: !exists})
	}
	group.Mutations = nil
	for path, mutation := range tc.Mutations {
		group.Mutations = append(group.Mutations, batch.ConversationMutation{
			Row: logicalRow(path), Fields: mutation.Fields, RemoveFields: mutation.RemoveFields,
		})
	}
	return group
}

func (b *bench) assertPythonRow(t *testing.T, path string, want map[string]json.RawMessage) {
	t.Helper()
	stored, err := b.db.Raw.Doc("users/" + testOwner + "/" + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	row := stored.Data()
	for _, field := range protectedNames() {
		if raw := row[field]; raw != nil && truthy(row[field+"_compressed"]) {
			if decodeErr := unwrapStored(b.store.Codec, row, field); decodeErr != nil {
				t.Fatal(decodeErr)
			}
		}
	}
	if normalizeErr := b.normalizeOpaqueFields(row); normalizeErr != nil {
		t.Fatal(normalizeErr)
	}
	got, err := wireFields(row)
	if err != nil {
		t.Fatal(err)
	}
	pythonRow, err := firestoreFields(want)
	if err != nil {
		t.Fatal(err)
	}
	want, err = wireFields(pythonRow)
	if err != nil {
		t.Fatal(err)
	}
	for key, expected := range want {
		if !bytes.Equal(expected, got[key]) {
			t.Errorf("%s.%s = %s, want %s", path, key, got[key], expected)
		}
	}
	for key := range got {
		if _, ok := want[key]; !ok {
			t.Errorf("%s has unexpected field %s", path, key)
		}
	}
}

func unwrapStored(codec crypt.Codec, row map[string]any, field string) error {
	raw := row[field]
	switch value[string](row, "data_protection_level") {
	case "standard":
		if _, ok := raw.([]byte); !ok {
			return fmt.Errorf("standard %s lacks compressed bytes", field)
		}
	case "enhanced":
		if _, ok := raw.(string); !ok {
			return fmt.Errorf("enhanced %s lacks authenticated envelope", field)
		}
	}
	revealed, err := reveal(codec, testOwner, raw, true)
	if err == nil {
		row[field] = revealed
	}
	return err
}

func (b *bench) normalizeOpaqueFields(row map[string]any) error {
	for _, item := range value[[]any](row, transcriptField) {
		segment := asMap(item)
		if envelope := value[string](segment, groupingField); envelope != "" {
			fields, err := b.openJSON(envelope)
			if err != nil {
				return err
			}
			segment[groupingField] = fields
		}
	}
	if envelope := value[string](row, "home_display"); envelope != "" {
		fields, err := b.openJSON(envelope)
		if err != nil {
			return err
		}
		if version, err := hex.DecodeString(value[string](row, "home_display_version")); err != nil || len(version) != 16 {
			return ErrPlan
		}
		row["home_display"], row["home_display_version"] = fields, "<opaque>"
	}
	return nil
}

func (b *bench) openJSON(envelope string) (any, error) {
	plain, err := b.store.Codec.Open(testOwner, envelope)
	if err != nil {
		return nil, err
	}
	return parseJSON(plain)
}

func equalJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, firstErr := json.Marshal(a)
	right, secondErr := json.Marshal(b)
	if err := errors.Join(firstErr, secondErr); err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}

func TestFieldDeletesPreserveSiblingKeysAndNull(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	path := "users/" + testOwner + "/conversations/canonical"
	b.put(t, path, map[string]any{"nested": map[string]any{"drop": true, "keep": "x"}, "client_processing": "stale", "id": "canonical"})
	group := b.group(map[string]json.RawMessage{"nested.explicit_null": json.RawMessage("null")})
	group.Receipt.Outputs[0].Created = false
	group.Mutations[0].RemoveFields = []string{"nested.drop"}
	g := queue.GuardedForTest(t, testOwner, "assign")
	if _, err := b.store.ApplyWriteGroup(t.Context(), g, group); err != nil {
		t.Fatal(err)
	}
	stored, err := b.db.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	fields := stored.Data()
	if _, exists := fields["client_processing"]; exists {
		t.Fatal("client_processing survived invalidation")
	}
	if !equalJSON(t, fields["nested"], map[string]any{"keep": "x", "explicit_null": nil}) {
		t.Fatal("nested field deletion changed sibling keys or dropped null")
	}
}

func TestDiscoveryRefusesUnscopedFallback(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	g := queue.GuardedForTest(t, testOwner, "assign")
	query := batch.CandidateQuery{Authority: b.id.Authority, Part: batch.ProjectionPartInput{CaptureAt: 100, AudioEnd: 110}}
	// docstore.Tx now provides the owner-scoped transactional scan (PQ-DOCTX).
	if got, err := b.store.FindCandidates(t.Context(), g, query); err != nil || len(got.CandidateIDs) != 0 {
		t.Fatalf("owner-scoped discovery on an empty owner = %v, %v; want no candidates", got.CandidateIDs, err)
	}
	query.Part.TargetConversationID = "direct"
	if got, err := b.store.FindCandidates(t.Context(), g, query); err != nil || len(got.CandidateIDs) != 0 {
		t.Fatalf("explicit target ran discovery, err=%v", err)
	}
}

func TestCorrectedSpeechCannotMoveWithinPart(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	path := "users/" + testOwner + "/conversations/canonical"
	b.put(t, path, map[string]any{"id": "canonical", "has_transcript_corrections": true,
		"transcript_segments": []any{map[string]any{"id": "old", "text": "Original", "start": 1, "end": 1.5}}})
	overlay, err := b.store.Codec.Seal(testOwner, []byte(`[{"segment_index":0,"undone":true}]`))
	if err != nil {
		t.Fatal(err)
	}
	b.put(t, "users/"+testOwner+"/transcript_corrections/canonical",
		map[string]any{"source": map[string]any{"review_encrypted_v1": overlay}})
	group := b.group(map[string]json.RawMessage{
		transcriptField: json.RawMessage(`[{"id":"old","text":"Changed","start":1,"end":1.5}]`),
	})
	group.Receipt.Outputs[0].Created = false
	g := queue.GuardedForTest(t, testOwner, "assign")
	before := revisions(t, b, []string{path, contentPath})
	if _, err := b.store.ApplyWriteGroup(t.Context(), g, group); !errors.Is(err, batch.ErrProjectionConflict) {
		t.Fatalf("changed anchor returned %v", err)
	}
	if !slices.Equal(before, revisions(t, b, []string{path, contentPath})) {
		t.Fatal("invalid correction anchor changed conversation or receipt")
	}
	group.Mutations[0].Fields[transcriptField] = json.RawMessage(`[{"id":"old","text":"Original","start":1,"end":1.5},{"id":"new","text":"Appended","start":2,"end":3}]`)
	if _, err := b.store.ApplyWriteGroup(t.Context(), g, group); err != nil {
		t.Fatalf("append preserving the anchor failed: %v", err)
	}
}

func TestDiscoveryFindsClosestThroughOwnerScopedTxScan(t *testing.T) {
	t.Parallel()
	b := fixture(t)
	at := func(s int64) time.Time { return time.Unix(s, 0).UTC() }
	b.put(t, "users/"+testOwner+"/conversations/near", map[string]any{"id": "near", "started_at": at(95), "finished_at": at(112), "created_at": at(200)})
	b.put(t, "users/"+testOwner+"/conversations/outside", map[string]any{"id": "outside", "started_at": at(500), "finished_at": at(600), "created_at": at(700)})
	b.put(t, "users/other-owner/conversations/near", map[string]any{"id": "near", "started_at": at(95), "finished_at": at(112), "created_at": at(900)})
	g := queue.GuardedForTest(t, testOwner, "assign")
	query := batch.CandidateQuery{Authority: b.id.Authority, Part: batch.ProjectionPartInput{CaptureAt: 100, AudioEnd: 110}}
	got, err := b.store.FindCandidates(t.Context(), g, query)
	if err != nil || !slices.Equal(got.CandidateIDs, []string{"near"}) {
		t.Fatalf("candidates = %v, %v; want [near] from the owner's own conversations", got.CandidateIDs, err)
	}
}
