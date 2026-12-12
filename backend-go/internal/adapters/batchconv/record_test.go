package batchconv

import (
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const recordOracle = "../../batchcompare/testdata/record/golden.json"

// oracleValue converts the oracle's exact numbers and RFC 3339 strings into
// the decoded types a Firestore read produces.
func oracleValue(value any) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, child := range v {
			out[key] = oracleValue(child)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, child := range v {
			out[i] = oracleValue(child)
		}
		return out
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return n
		}
		if f, err := v.Float64(); err == nil {
			return f
		}
	case string:
		if at, err := time.Parse(time.RFC3339Nano, v); err == nil {
			return at.UTC()
		}
	}
	return value
}

func oracleRow(value any) rules.AssignmentRow {
	row, ok := oracleValue(value).(map[string]any)
	if !ok {
		return nil
	}
	return row
}

func oracleString(row map[string]any, key string) string {
	s, ok := row[key].(string)
	if !ok {
		return ""
	}
	return s
}

func oracleNumber(row map[string]any, key string) float64 {
	switch n := oracleValue(row[key]).(type) {
	case int64:
		return float64(n)
	case float64:
		return n
	}
	return 0
}

func oracleMedia(c batchcompare.RecordCase) rules.AssignmentMedia {
	unit, payload := c.Unit, oracleRow(c.Payload)
	media := rules.AssignmentMedia{
		OwnerID: oracleString(unit, "owner_id"), SegmentID: oracleString(unit, "segment_id"), BatchSegmentID: oracleString(unit, "segment_id"),
		CaptureAt: oracleNumber(unit, "capture_at"), Duration: oracleNumber(unit, "duration_seconds"), TimingStore: "batch",
		AudioSeconds: oracleNumber(payload, "audio_seconds"), Language: oracleString(payload, "language"), Provider: oracleString(payload, "words_provider"),
	}
	if rawWords, ok := payload["words"].([]any); ok {
		for _, raw := range rawWords {
			word, ok := raw.(map[string]any)
			if !ok {
				continue
			}
			clock, ok := word["timestamp"].([]any)
			if !ok || len(clock) < 2 {
				continue
			}
			media.Words = append(media.Words, rules.AssignmentWord{Text: oracleString(word, "word"), Start: oracleNumber(map[string]any{"v": clock[0]}, "v"),
				End: oracleNumber(map[string]any{"v": clock[1]}, "v")})
		}
	}
	if diarization, ok := payload["diarization"].(map[string]any); ok {
		if rawTurns, ok := diarization["turns"].([]any); ok {
			for _, raw := range rawTurns {
				turn, ok := raw.(map[string]any)
				if !ok {
					continue
				}
				media.Turns = append(media.Turns, rules.AssignmentTurn{Speaker: oracleString(turn, "speaker"),
					Start: oracleNumber(turn, "start"), End: oracleNumber(turn, "end")})
			}
		}
	}
	return media
}

func oraclePolicy(flags map[string]bool) rules.AssignmentPolicy {
	return rules.AssignmentPolicy{RecordedTime: flags["RecordedTime"], VendorTurns: flags["VendorTurns"],
		RequireLiveTarget: flags["RequireLiveTarget"], ManualEndMarker: flags["ManualEndMarker"]}
}

// asPlanTree gives Go's plan the same shape as the decoded Python plan.
func asPlanTree(t *testing.T, plan rules.AssignmentPlan, reads, writes uint64) batchcompare.RecordReplacementPlan {
	t.Helper()
	changes := map[string]any{}
	for path, write := range plan.Changes {
		changes[path] = map[string]any{"Operation": write.Operation, "Fields": write.Fields}
	}
	return batchcompare.RecordReplacementPlan{ConversationID: plan.ConversationID, Created: plan.Created,
		Transcript: plan.Transcript, Survivors: plan.Survivors, Changes: changes,
		Firestore: &batchcompare.FirestoreOperations{Reads: &reads, Writes: &writes}}
}

// TestRecordReplacementPythonParity replays every record oracle case through
// the Go record mode: binding to span, record-origin incoming build, the
// witness read loop and the obligation reread. The plan must match Python
// field for field and stay within 1.05x Python's reads and writes per part.
func TestRecordReplacementPythonParity(t *testing.T) {
	t.Parallel()
	cases, err := batchcompare.DecodeRecordCases(mustReadOracle(t, recordOracle))
	if err != nil {
		t.Fatal(err)
	}
	if len(cases) < 4 {
		t.Fatalf("record oracle has %d cases", len(cases))
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			var err error
			binding := RecordBinding{TargetID: c.Binding.TargetID, SegmentIDs: c.Binding.SegmentIDs,
				Native: c.Binding.Native, Partial: c.Binding.Partial}
			media := oracleMedia(c)
			unit := RecordUnit{CaptureAt: media.CaptureAt, Duration: media.Duration, TerminalEmptyOutcome: c.TerminalEmptyOutcome}
			var parts []rules.AssignmentMedia
			if unit.TerminalEmptyOutcome == "" {
				parts, err = rules.SplitAssignmentMedia(media, 300, urlUUID)
				if err != nil || len(parts) != len(c.Steps) {
					t.Fatalf("split produced %d parts: %v", len(parts), err)
				}
			}
			for _, step := range c.Steps {
				span := RecordSpan(binding, unit)
				assertSameSpan(t, span, step.Span)
				var incoming rules.AssignmentRow
				if parts == nil {
					incoming = RecordSilenceIncoming(binding, unit, "standard")
				} else {
					incoming, err = rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
						Media: parts[step.PartIndex], RecordOrigin: true, AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: urlUUID,
						Binding: rules.ProjectionBinding{Source: "omi", ClientDeviceID: "fixture-device", DataProtectionLevel: "standard"},
					})
					if err != nil {
						t.Fatal(err)
					}
				}
				rows := map[string]rules.AssignmentRow{}
				for path, row := range step.Input.Rows {
					rows[path] = oracleRow(row)
				}
				read := map[string]bool{}
				var reads uint64
				reader := recordReader{
					document: func(path string) (rules.AssignmentRow, error) {
						if read[path] {
							t.Errorf("read %s twice", path)
						}
						read[path] = true
						reads++
						return maps.Clone(rows[path]), nil
					},
					obligation: func() (bool, error) {
						reads++
						return slices.ContainsFunc(c.Obligations, func(job map[string]any) bool {
							return job["registration_origin"] == "restore"
						}), nil
					},
				}
				plan, err := planRecord(RecordPlanInput{OwnerID: step.Input.OwnerID, Binding: binding, Span: span, Incoming: incoming,
					Now: step.Input.Now, ArrivalAt: step.Input.Now, Policy: oraclePolicy(step.Input.Policy)}, reader)
				if err != nil {
					t.Fatal(err)
				}
				report := batchcompare.CompareRecordReplacement(step.Expected, asPlanTree(t, plan, reads, uint64(len(plan.Changes))))
				if report.InputError || report.GateCount != 0 {
					for _, diff := range report.Diffs {
						t.Errorf("part %d: %s %s", step.PartIndex, diff.Path, diff.Kind)
					}
					t.Fatalf("Go record replacement differs from Python: input error %v, %d gaps", report.InputError, report.GateCount)
				}
			}
		})
	}
}

func assertSameSpan(t *testing.T, span rules.AssignmentReplacement, python map[string]any) {
	t.Helper()
	want := oracleRow(python)
	_, preserve := want["preserve_existing"]
	whole, ok := want["whole_native_record"].(bool)
	if !ok {
		whole = false
	}
	outcome := oracleString(want, "terminal_empty_outcome")
	if span.Start != oracleNumber(want, "start") || span.End != oracleNumber(want, "end") ||
		span.PreserveExisting != preserve || span.WholeNativeRecord != whole || span.TerminalEmptyOutcome != outcome {
		t.Fatalf("span %+v differs from Python %v", span, python)
	}
}

func TestRecordSpanExternalCallersUnchanged(t *testing.T) {
	t.Parallel()
	whole := RecordSpan(RecordBinding{TargetID: "r", SegmentIDs: []string{"a"}, Native: true}, RecordUnit{CaptureAt: 10, Duration: 5})
	if !whole.WholeNativeRecord || whole.PreserveExisting || whole.Start != 10 || whole.End != 15 {
		t.Fatalf("single native unit: %+v", whole)
	}
	held := RecordSpan(RecordBinding{TargetID: "r", SegmentIDs: []string{"a", "b"}, Native: true}, RecordUnit{CaptureAt: 10, Duration: 5})
	partial := RecordSpan(RecordBinding{TargetID: "r", SegmentIDs: []string{"a"}, Native: true, Partial: true}, RecordUnit{CaptureAt: 10, Duration: 5})
	wal := RecordSpan(RecordBinding{TargetID: "r", SegmentIDs: []string{"a"}}, RecordUnit{CaptureAt: 10, Duration: 5})
	if held.WholeNativeRecord || partial.WholeNativeRecord || !partial.PreserveExisting || wal.WholeNativeRecord {
		t.Fatalf("manual End must need one whole native unit: %+v %+v %+v", held, partial, wal)
	}
	if _, err := planRecord(RecordPlanInput{}, recordReader{}); err == nil {
		t.Fatal("record mode planned without a target")
	}
}

func recordTestIncoming(t *testing.T, owner string, capture float64, text string) rules.AssignmentRow {
	t.Helper()
	media := rules.AssignmentMedia{OwnerID: owner, SegmentID: "unit", BatchSegmentID: "unit", CaptureAt: capture, Duration: 6,
		AudioSeconds: 6, TimingStore: "batch", Language: "en", Provider: "parakeet",
		Words: []rules.AssignmentWord{{Text: text, Start: 1.25, End: 4.75}},
		Turns: []rules.AssignmentTurn{{Speaker: "SPEAKER_02", Start: 1, End: 5}}}
	incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{Media: media, RecordOrigin: true,
		AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: urlUUID,
		Binding: rules.ProjectionBinding{Source: "omi", ClientDeviceID: "device", DataProtectionLevel: "standard"}})
	if err != nil {
		t.Fatal(err)
	}
	return incoming
}

// TestReplaceRecordWritesOnceUnderTheFence runs the record mode against the
// emulator: it reads the anchor, target, tombstones and, for the discarded
// target, the obligation; writes one protected update; and clears the client
// projection. A deleted target refuses without writing.
func TestReplaceRecordWritesOnceUnderTheFence(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	const owner = "record-owner"
	user := db.Raw.Collection("users").Doc(owner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	start := time.Unix(1700000400, 0).UTC()
	target := user.Collection("conversations").Doc("record")
	if _, err := target.Set(ctx, map[string]any{
		"id": "record", "status": "completed", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": start.Add(5 * time.Second), "source": "omi",
		"discarded": true, "relevance_decision": map[string]any{"verdict": "discard", "decided_by": "rule"},
		"sync_content_revision": int64(3), "client_processing": map[string]any{"state": "stale"},
		"transcript_segments": []any{map[string]any{"id": "provisional", "text": "provisional", "start": 1.5, "end": 4.5,
			"speaker": "SPEAKER_00", "speaker_id": int64(4), "is_user": false, "person_id": nil}},
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Raw.Collection("batch_pipeline_v1_jobs").Doc("unit").Set(ctx, map[string]any{"registration_origin": "restore"}); err != nil {
		t.Fatal(err)
	}
	ops := map[string]int{}
	writer := testSessionWriter(t, db, ops)
	a := queuetest.Admitting(t, owner)
	binding := RecordBinding{TargetID: "record", SegmentIDs: []string{"unit"}, Native: true}
	unit := RecordUnit{CaptureAt: float64(start.Unix()), Duration: 6}
	request := RecordRequest{Obligation: []string{"batch_pipeline_v1_jobs", "unit"}, Plan: RecordPlanInput{
		OwnerID: owner, Binding: binding, Span: RecordSpan(binding, unit), Incoming: recordTestIncoming(t, owner, unit.CaptureAt, "Batch words."),
		Now: start.Add(time.Hour), ArrivalAt: start.Add(time.Hour), Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
	}}
	plan, err := writer.ReplaceRecord(ctx, a, request)
	if err != nil || plan.ConversationID != "record" {
		t.Fatalf("replace: %+v %v", plan.ConversationID, err)
	}
	snap, err := target.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	stored := snap.Data()
	logical, err := decode(writer.Codec, owner, stored)
	if err != nil {
		t.Fatal(err)
	}
	segments := asSegments(logical[transcriptField])
	if len(segments) != 1 || value[string](asMap(segments[0]), "text") != "Batch words." {
		t.Fatalf("transcript: %v", segments)
	}
	if _, cleared := stored[clientProcessingField]; cleared || stored["discarded"] != true ||
		stored["sync_content_revision"] != int64(4) || stored["record_projection_revision"] != int64(1) || stored["sync_live_target"] != true {
		t.Fatalf("record fields: %v", stored)
	}
	// Python reads the anchor, target, both tombstones and the obligation.
	reads := 5
	if _, budgeted := any(writer.Docs).(sessionTransaction); !budgeted {
		reads++
	}
	if ops["record/read"] != reads || ops["record/write"] != 1 {
		t.Fatalf("record operations: %v", ops)
	}
	if _, err := user.Collection("deleted_conversations").Doc("record").Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if _, err := writer.ReplaceRecord(ctx, a, request); err == nil || ops["record/write"] != 1 {
		t.Fatalf("tombstoned record accepted a write: %v %v", err, ops)
	}
}

func TestRecordFieldsEncodesPlannedTranscriptAndFailsClosedWithoutObligation(t *testing.T) {
	t.Parallel()
	const owner = "record-owner"
	start := time.Unix(1700000400, 0).UTC()
	binding := RecordBinding{TargetID: "record", SegmentIDs: []string{"unit"}, Native: true}
	unit := RecordUnit{CaptureAt: float64(start.Unix()), Duration: 6}

	// F2: A discarded target with no obligation reader must fail closed so a
	// pending restore cannot be bypassed by omitting RecordRequest.Obligation.
	discardedRow := map[string]any{
		"id": "record", "status": "completed", "data_protection_level": "standard", "record_lane_owner": "batch_live_v1",
		"started_at": start, "created_at": start, "finished_at": start.Add(5 * time.Second), "source": "omi",
		"discarded": true, "relevance_decision": map[string]any{"verdict": "discard", "decided_by": "rule"},
		"sync_content_revision": int64(3),
	}
	_, err := planRecord(RecordPlanInput{
		OwnerID: owner, Binding: binding, Span: RecordSpan(binding, unit),
		Incoming: recordTestIncoming(t, owner, unit.CaptureAt, "Batch words."),
		Now:      start.Add(time.Hour), ArrivalAt: start.Add(time.Hour),
		Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
	}, recordReader{document: func(path string) (row rules.AssignmentRow, err error) {
		if path == "conversations/record" {
			return maps.Clone(discardedRow), nil
		}
		return row, nil
	}})
	if !errors.Is(err, rules.AssignmentError("record_obligation_missing")) {
		t.Fatalf("discarded target without obligation = %v, want record_obligation_missing", err)
	}

	// F1 + F3: recordFields must convert []rules.AssignmentRow to []any before
	// protect() so standard & enhanced sealing succeed without the emulator,
	// and must invalidate home_list_transcript when transcript_segments changes.
	for _, level := range []string{"standard", "enhanced"} {
		t.Run(level, func(t *testing.T) {
			t.Parallel()
			stored := map[string]any{
				"id": "record", "status": "completed", "data_protection_level": level, "record_lane_owner": "batch_live_v1",
				"started_at": start, "created_at": start, "finished_at": start.Add(5 * time.Second), "source": "omi",
				"sync_content_revision": int64(3), "client_processing": map[string]any{"state": "stale"},
				"home_list_transcript": "stale preview", "home_list_transcript_source_version": int64(1),
				"transcript_segments": []any{map[string]any{"id": "provisional", "text": "provisional", "start": 1.5, "end": 4.5,
					"speaker": "SPEAKER_00", "speaker_id": int64(4), "is_user": false, "person_id": nil}},
			}
			plan, err := planRecord(RecordPlanInput{
				OwnerID: owner, Binding: binding, Span: RecordSpan(binding, unit),
				Incoming: recordTestIncoming(t, owner, unit.CaptureAt, "Batch words."),
				Now:      start.Add(time.Hour), ArrivalAt: start.Add(time.Hour),
				Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
			}, recordReader{document: func(path string) (row rules.AssignmentRow, err error) {
				if path == "conversations/record" {
					return maps.Clone(stored), nil
				}
				return row, nil
			}})
			if err != nil {
				t.Fatalf("planRecord: %v", err)
			}
			write := plan.Changes["conversations/record"]
			writer := SessionWriter{Codec: crypt.New("0123456789abcdef0123456789abcdef"), Clock: clock.Fixed{T: start.Add(time.Hour)}}
			fields, err := writer.recordFields(owner, stored, write.Fields)
			if err != nil {
				t.Fatalf("recordFields(%s): %v", level, err)
			}
			if fields[clientProcessingField] != docstore.DeleteField {
				t.Fatalf("client_processing = %#v, want DeleteField", fields[clientProcessingField])
			}
			if val, ok := fields["home_list_transcript"]; !ok || val != nil {
				t.Fatalf("home_list_transcript = %#v (ok=%v), want nil", val, ok)
			}
			if val, ok := fields["home_list_transcript_source_version"]; !ok || val != nil {
				t.Fatalf("home_list_transcript_source_version = %#v (ok=%v), want nil", val, ok)
			}
			merged := maps.Clone(stored)
			maps.Copy(merged, fields)
			decoded, err := decode(writer.Codec, owner, merged)
			if err != nil {
				t.Fatalf("decode(%s): %v", level, err)
			}
			segments := asSegments(decoded[transcriptField])
			if len(segments) != 1 || value[string](asMap(segments[0]), "text") != "Batch words." {
				t.Fatalf("decoded segments(%s) = %#v", level, segments)
			}
		})
	}
}

// mustReadOracle reads a committed oracle fixture; the family package does no I/O.
func mustReadOracle(t *testing.T, path string) []byte {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func TestRewritePreservesSpeakerID(t *testing.T) {
	t.Parallel()
	for _, level := range []string{"standard", "enhanced"} {
		t.Run(level, func(t *testing.T) {
			t.Parallel()
			codec := crypt.New("0123456789abcdef0123456789abcdef")
			stored := map[string]any{"data_protection_level": level, transcriptField: []any{map[string]any{"speaker": "SPEAKER_00", "speaker_id": int64(4), "text": "kept"}}}
			if err := sealField(codec, "owner", level, transcriptField, stored); err != nil {
				t.Fatal(err)
			}
			planned, err := decode(codec, "owner", stored)
			if err != nil {
				t.Fatal(err)
			}
			planned[transcriptField] = append(asSegments(planned[transcriptField]), map[string]any{"text": "new", "speaker": "SPEAKER_00", "speaker_id": 7})
			writer := SessionWriter{Codec: codec, Clock: clock.Fixed{}}
			fields, err := writer.recordFields("owner", stored, planned)
			if err != nil {
				t.Fatal(err)
			}
			result, err := decode(codec, "owner", fields)
			if err != nil {
				t.Fatal(err)
			}
			if got := asMap(asSegments(result[transcriptField])[1])["speaker_id"]; got != json.Number("7") {
				t.Errorf("assigned speaker_id = %v, want 7", got)
			}
			if got := asMap(asSegments(result[transcriptField])[0])["speaker_id"]; got != json.Number("4") {
				t.Fatalf("retained speaker_id = %v, want 4", got)
			}
		})
	}
}

func TestSparseGroupingEvidence(t *testing.T) {
	t.Parallel()
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	for _, count := range []int{1, 257} {
		segments := make([]any, 257)
		for i := range segments {
			row := map[string]any{"id": i}
			if i < count {
				row["provider_speaker"] = map[string]any{"id": 1}
			}
			segments[i] = row
		}
		if err := prepareSegments(codec, "owner", segments, time.Time{}, false); err != nil {
			t.Fatal(err)
		}
		for i, item := range segments {
			row := asMap(item)
			if _, ok := row["provider_speaker"]; ok {
				t.Fatal("plaintext evidence retained")
			}
			sealed := value[string](row, groupingField)
			if count == 1 && i == 0 {
				if !validGrouping(codec, "owner", sealed, i) {
					t.Fatal("lost the only encrypted sidecar on a long transcript")
				}
			} else if sealed != "" {
				t.Fatalf("unexpected sidecar at %d for count %d", i, count)
			}
		}
	}
}
