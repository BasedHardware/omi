package rules

import (
	"bytes"
	"crypto/sha1"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"strings"
	"testing"
	"time"
)

type assignmentGolden struct {
	Name          string         `json:"Name"`
	Unit          map[string]any `json:"Unit"`
	Payload       map[string]any `json:"Payload"`
	Authoritative bool           `json:"Authoritative"`
	Steps         []struct {
		PartIndex int           `json:"PartIndex"`
		Built     AssignmentRow `json:"Built"`
		Input     struct {
			OwnerID          string                   `json:"OwnerID"`
			Incoming         AssignmentRow            `json:"Incoming"`
			Rows             map[string]AssignmentRow `json:"Rows"`
			TargetID         string                   `json:"TargetID"`
			CandidateID      string                   `json:"CandidateID"`
			LiveCandidateIDs []string                 `json:"LiveCandidateIDs"`
			Now              time.Time                `json:"Now"`
			Policy           map[string]bool          `json:"Policy"`
			FullIDs          []string                 `json:"FullIDs"`
		} `json:"Input"`
		Expected map[string]any `json:"Expected"`
	} `json:"Steps"`
}

func TestAssignmentPythonGoldens(t *testing.T) {
	t.Parallel()
	path := "testdata/assign/golden.json"
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cases []assignmentGolden
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			testAssignmentGolden(t, tc)
		})
	}
}

func testAssignmentGolden(t *testing.T, tc assignmentGolden) {
	t.Helper()
	media := assignGoldenMedia(tc.Unit, tc.Payload)
	parts, err := SplitAssignmentMedia(media, 300, assignmentTestUUID)
	if err != nil || len(parts) != len(tc.Steps) {
		t.Fatalf("split produced %d parts: %v", len(parts), err)
	}
	for _, step := range tc.Steps {
		fixture := step.Input
		in := AssignmentInput{OwnerID: fixture.OwnerID, Incoming: fixture.Incoming, Rows: fixture.Rows, TargetID: fixture.TargetID,
			CandidateID: fixture.CandidateID, LiveCandidateIDs: fixture.LiveCandidateIDs, Now: fixture.Now, FullIDs: fixture.FullIDs,
			Policy: assignGoldenPolicy(fixture.Policy)}
		assignGoldenInputs(&in)
		built, err := BuildAssignmentIncoming(AssignmentBuildInput{
			Media: parts[step.PartIndex], Binding: ProjectionBinding{Source: "omi", ClientDeviceID: "fixture-device", DataProtectionLevel: "standard"},
			RecordOrigin: in.Replacement != nil, AuthoritativeLabels: tc.Authoritative, VendorTurns: in.Policy.VendorTurns,
			UUIDv5URL: assignmentTestUUID,
		})
		if err != nil {
			t.Fatal(err)
		}
		assertAssignmentBytes(t, "incoming", built, step.Built)
		// Use the Go-built incoming row so that a builder discrepancy cannot
		// be hidden by copying the expected Python payload into the planner.
		if evidence := assignObject(in.Incoming["capture_evidence"]); assignText(evidence, "capability") == "source_position" {
			built["capture_evidence"] = evidence
		}
		in.Incoming = built
		plan, err := PlanAssignment(in)
		if err != nil {
			t.Fatal(err)
		}
		assertAssignmentBytes(t, "plan", map[string]any{
			"ConversationID": plan.ConversationID, "Created": plan.Created, "Transcript": plan.Transcript,
			"Survivors": plan.Survivors, "Changes": plan.Changes,
		}, step.Expected)
	}
}

func assignGoldenMedia(item, payload AssignmentRow) AssignmentMedia {
	media := AssignmentMedia{
		OwnerID: assignText(item, "owner_id"), SegmentID: assignText(item, "segment_id"), BatchSegmentID: assignText(item, "segment_id"),
		CaptureAt: assignNumber(item, "capture_at"), Duration: assignNumber(item, "duration_seconds"), TimingStore: assignText(item, "timing_store"),
		AudioSeconds: assignNumber(payload, "audio_seconds"), SpeechSeconds: assignNumber(payload, "speech_seconds"),
		Language: assignText(payload, "language"), Provider: assignText(payload, "words_provider"), RecoveryVersion: int(assignNumber(payload, "recovery_version")),
	}
	for _, word := range assignList(payload["words"]) {
		clock, ok := word["timestamp"].([]any)
		if !ok || len(clock) != 2 {
			continue
		}
		start, startOK := clock[0].(float64)
		end, endOK := clock[1].(float64)
		if !startOK || !endOK {
			continue
		}
		media.Words = append(media.Words, AssignmentWord{Text: assignText(word, "word"), Speaker: assignText(word, "speaker"), Start: start, End: end})
	}
	media.Turns = assignGoldenTurns(assignObject(payload["diarization"])["turns"])
	if spans, ok := payload["speech_spans"]; ok {
		media.SpeechSpans = assignGoldenTurns(spans)
	}
	return media
}

func assignGoldenTurns(value any) []AssignmentTurn {
	rows := assignList(value)
	result := make([]AssignmentTurn, 0, len(rows))
	for _, row := range rows {
		result = append(result, AssignmentTurn{Speaker: assignText(row, "speaker"), Start: assignNumber(row, "start"), End: assignNumber(row, "end")})
	}
	return result
}

func assignGoldenPolicy(p map[string]bool) AssignmentPolicy {
	return AssignmentPolicy{LiveOverlap: p["LiveOverlap"], LiveDedupe: p["LiveDedupe"], SafetyWAL: p["SafetyWAL"],
		RecordedTime: p["RecordedTime"], V3: p["V3"], VendorTurns: p["VendorTurns"], Flatten: p["Flatten"]}
}

func assignGoldenInputs(in *AssignmentInput) {
	in.UUIDv5URL = assignmentTestUUID
	in.ArrivalAt = assignTime(AssignmentRow{"at": assignGoldenTime(in.Incoming["arrival_at"])}, "at")
	if raw := assignObject(in.Incoming["_batch_replace_live"]); raw != nil {
		in.Replacement = &AssignmentReplacement{Start: assignNumber(raw, "start"), End: assignNumber(raw, "end"),
			PreserveExisting: assignTruthy(raw["preserve_existing"]), WholeNativeRecord: assignTruthy(raw["whole_native_record"])}
	}
	if cuts, ok := in.Incoming["_v3_end_cuts"].([]any); ok {
		in.EndBefore = assignTime(AssignmentRow{"cut": assignGoldenTime(cuts[0])}, "cut")
		in.EndAfter = assignTime(AssignmentRow{"cut": assignGoldenTime(cuts[1])}, "cut")
	}
	for _, row := range in.Rows {
		assignGoldenTimes(row)
	}
}

func assignGoldenTime(value any) any {
	if s, ok := value.(string); ok {
		if at, err := time.Parse(time.RFC3339Nano, s); err == nil {
			return at.UTC()
		}
	}
	return value
}

func assignGoldenTimes(value any) any {
	switch v := value.(type) {
	case AssignmentRow:
		for k, x := range v {
			v[k] = assignGoldenTimes(x)
		}
	case []any:
		for i, x := range v {
			v[i] = assignGoldenTimes(x)
		}
	default:
		return assignGoldenTime(v)
	}
	return value
}

func assertAssignmentBytes(t *testing.T, label string, got, want any) {
	t.Helper()
	gotJSON := assignmentCanonicalJSON(t, got)
	wantJSON := assignmentCanonicalJSON(t, want)
	if !bytes.Equal(gotJSON, wantJSON) {
		for i := 0; i < min(len(gotJSON), len(wantJSON)); i++ {
			if gotJSON[i] != wantJSON[i] {
				t.Fatalf("%s bytes differ at %d\nGo: %s\nPython: %s", label, i,
					gotJSON[max(0, i-45):min(len(gotJSON), i+160)], wantJSON[max(0, i-45):min(len(wantJSON), i+160)])
			}
		}
		t.Fatalf("%s bytes differ in length: Go %d, Python %d", label, len(gotJSON), len(wantJSON))
	}
}

func assignmentCanonicalJSON(t *testing.T, value any) []byte {
	t.Helper()
	raw, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	var decoded any
	if err = json.Unmarshal(raw, &decoded); err != nil {
		t.Fatal(err)
	}
	decoded = assignGoldenTimes(decoded)
	canonical, err := json.Marshal(decoded)
	if err != nil {
		t.Fatal(err)
	}
	return canonical
}

func assignmentTestUUID(name string) string {
	urlNamespace := []byte{0x6b, 0xa7, 0xb8, 0x11, 0x9d, 0xad, 0x11, 0xd1, 0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8}
	hash := sha1.Sum(append(urlNamespace, name...))
	hash[6] = (hash[6] & 0x0f) | 0x50
	hash[8] = (hash[8] & 0x3f) | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", hash[:4], hash[4:6], hash[6:8], hash[8:10], hash[10:16])
}

func TestAssignmentBoundaries(t *testing.T) {
	t.Parallel()
	at := time.Unix(1700000400, 0).UTC()
	for _, tc := range []struct {
		name  string
		start time.Time
		want  bool
	}{
		{"before previous End", at.Add(-time.Nanosecond), true},
		{"at previous End", at, false},
		{"before next End", at.Add(time.Second - time.Nanosecond), false},
		{"at next End", at.Add(time.Second), true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := assignSeparated(tc.start, at, at.Add(time.Second)); got != tc.want {
				t.Fatalf("separated = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestAssignmentRequestsPointWitnesses(t *testing.T) {
	t.Parallel()
	at := time.Unix(1700000400, 0).UTC()
	in := AssignmentInput{Incoming: AssignmentRow{
		"id": "anchor", "started_at": at, "finished_at": at.Add(time.Second), "data_protection_level": "standard",
	}, Rows: map[string]AssignmentRow{}, RequireReadWitnesses: true}
	for range 3 {
		plan, err := PlanAssignment(in)
		if err != nil {
			t.Fatal(err)
		}
		if len(plan.PointReads) == 0 {
			if _, ok := plan.Changes["conversations/anchor"]; !ok {
				t.Fatal("witnessed plan did not write the anchor")
			}
			return
		}
		if len(plan.Changes) > 0 {
			t.Fatal("plan emitted a write without witnesses")
		}
		for _, path := range plan.PointReads {
			in.Rows[path] = nil
		}
	}
	t.Fatal("witnessed absence did not settle")
}

func TestAssignmentSpeakerAllocationAndGapPolicy(t *testing.T) {
	t.Parallel()
	a := newAssignmentSpeakers([]AssignmentRow{{"speaker_id": 98, "speaker": "SPEAKER_02", "speaker_id_scope": "sync:stream", "is_user": true}})
	for _, tc := range []struct {
		name, scope, label string
		owner              bool
		want               int
	}{
		{"hydrated spelling", "sync:stream", "SPEAKER_2", false, 98},
		{"legacy owner reuse", "sync:other", "SPEAKER_0", true, 98},
		{"authoritative label skips reserved number", "final:batch:other", "SPEAKER_0", true, 100},
	} {
		row := AssignmentRow{"speaker_id_scope": tc.scope, "speaker": tc.label, "is_user": tc.owner}
		a.assign(row)
		if got := int(assignNumber(row, "speaker_id")); got != tc.want {
			t.Errorf("%s = %d, want %d", tc.name, got, tc.want)
		}
	}
	words := []AssignmentWord{{Text: "before", Start: 0, End: 1}, {Text: "gap", Start: 2, End: 3}, {Text: "point", Start: 4, End: 4}}
	for _, authoritative := range []bool{false, true} {
		segments, err := BuildAssignmentSegments(AssignmentBuildInput{Media: AssignmentMedia{
			SegmentID: "unit", Duration: 4, AudioSeconds: 4, Words: words, Turns: []AssignmentTurn{{Speaker: "SPEAKER_02", Start: 0, End: 1}}},
			AuthoritativeLabels: authoritative, UUIDv5URL: assignmentTestUUID})
		if err != nil {
			t.Fatal(err)
		}
		if authoritative && (len(segments) != 3 || assignText(segments[1], "speaker_match_source") != "batch_abstention") ||
			!authoritative && len(segments) != 2 {
			t.Fatalf("incorrect grouping for authoritative=%v", authoritative)
		}
		if !strings.HasSuffix(assignText(segments[len(segments)-1], "speaker"), "_point_2") {
			t.Fatal("point words must remain separate")
		}
	}
}

func TestAssignmentFrameCoverageRequiresFullValidatedLifetime(t *testing.T) {
	t.Parallel()
	const root = "f60e96fb-808c-43d5-a660-dbf10cd6c47a"
	receipt := AssignmentRow{"capture_root": root, "clock_epoch": 0, "rate_hz": 16000, "channel": "mono",
		"source_start_frame": 0, "source_end_frame": 4, "source_start_offset": 10, "source_end_offset": 0, "segment_id": "part"}
	env := AssignmentRow{"version": 1, "origin": "sync_vad", "coverage": "mapped", "capability": "source_position", "receipts": []AssignmentRow{receipt}}
	run := AssignmentRow{"capture_root": root, "clock_epoch": 0, "rate_hz": 16000, "channel": "mono",
		"source_frame_start": 0, "source_frame_end": 4, "decoded_sample_start": 0, "decoded_sample_end": 1280,
		"samples_per_frame": 320, "receipt_wall_start": 10, "receipt_wall_end": 10.08}
	proof := AssignmentRow{"version": 1, "origin": "live", "coverage": "mapped", "capability": "source_position", "proof": "committed_transcript_v1",
		"conflicts": 0, "runs": []AssignmentRow{run}, "lifetime": AssignmentRow{
			"version": 1, "conflicts": 0, "complete": true, "history": []AssignmentRow{maps.Clone(run)},
		}}
	segments := []AssignmentRow{{"id": "part"}}
	if !assignCoveredIndices(segments, env, proof)[0] {
		t.Fatal("did not accept committed live coverage")
	}
	run["source_frame_end"], run["decoded_sample_end"] = 3, 960
	if assignCoveredIndices(segments, env, proof)[0] {
		t.Fatal("a partial range authorized suppression")
	}
}

// Mirrors Python config.record_wal_duplicate.has_retained_custody.
func TestAssignmentRetainedWALFields(t *testing.T) {
	t.Parallel()
	for field, value := range map[string]any{
		"wal_duplicate_settled_v1": true, "wal_duplicate_retained_donors_v1": []any{"donor"}, "wal_duplicate_merge_target_v1": "target",
		"record_wal_original_v1": int64(1), "record_wal_projected_original_ids_v1": []any{"bp_wh_held"},
	} {
		if !assignRetainedWAL(AssignmentRow{field: value}) {
			t.Errorf("%s does not hold the conversation in place", field)
		}
	}
	if assignRetainedWAL(AssignmentRow{"record_wal_original_v1": int64(0)}) {
		t.Error("an empty marker held the conversation")
	}
}

// SCA-9435: a conversation with saved phone audio keeps its own id, and new audio
// beside it is never refused. Mirrors test_sync_cross_job_assignment.py.
func TestAssignmentLeavesSavedPhoneAudioInPlace(t *testing.T) {
	t.Parallel()
	at := time.Unix(1700000400, 0).UTC()
	line := func(id string, offset time.Duration) AssignmentRow {
		return AssignmentRow{"id": id, "started_at": at.Add(offset), "finished_at": at.Add(offset + 10*time.Second), "source": "omi",
			"client_device_id": "pendant", "data_protection_level": "standard", "status": "completed",
			"transcript_segments": []any{map[string]any{"id": id + "-line", "text": "Words spoken in " + id + ".", "start": 0.0, "end": 9.5, "speaker_id": int64(0)}}}
	}
	for _, tc := range []struct {
		name, incoming, want string
		offset               time.Duration
		saved                any
		absorbed             bool
		target               string
	}{
		{"unmarked is absorbed", "late", "plain", 30 * time.Second, nil, true, ""},
		{"marked stays", "late", "plain", 30 * time.Second, int64(1), false, ""},
		{"its own retry returns to it", "held", "held", time.Minute, int64(1), false, ""},
		{"a neighbour may join it", "late", "held", 30 * time.Second, int64(1), true, "held"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			rows := map[string]AssignmentRow{}
			for id, offset := range map[string]time.Duration{"plain": 0, "held": time.Minute} {
				row := line(id, offset)
				row["sync_content_revision"] = int64(1)
				rows["conversations/"+id] = row
			}
			rows["conversations/held"]["record_wal_device_original_v1"] = tc.saved
			rows[assignRecent] = AssignmentRow{"entries": []any{map[string]any(rows["conversations/plain"]), map[string]any(rows["conversations/held"])}}
			plan, err := PlanAssignment(AssignmentInput{Incoming: line(tc.incoming, tc.offset), Rows: rows, TargetID: tc.target, CandidateID: "plain", Now: at,
				UUIDv5URL: assignmentTestUUID, Policy: AssignmentPolicy{}})
			if err != nil {
				t.Fatal(err)
			}
			if plan.ConversationID != tc.want {
				t.Fatalf("audio landed in %s, want %s", plan.ConversationID, tc.want)
			}
			other := map[string]string{"plain": "held", "held": "plain"}[tc.want]
			if _, moved := plan.Changes["conversations/"+other]; moved != tc.absorbed {
				t.Fatalf("%s absorbed = %v, want %v", other, moved, tc.absorbed)
			}
		})
	}
}

func TestAssignmentNestedWordClock(t *testing.T) {
	rows, err := BuildAssignmentSegments(AssignmentBuildInput{
		Media: AssignmentMedia{Duration: 5, AudioSeconds: 5, RecoveryVersion: 1,
			Words: []AssignmentWord{{Text: "hold", Start: 0, End: 5}, {Text: "on", Start: 1, End: 2}}},
		UUIDv5URL: func(s string) string { return s },
	})
	if err != nil || len(rows) != 1 || rows[0]["text"] != "Hold on" || assignNumber(rows[0], "end") != 5 {
		t.Fatalf("nested word shortened segment: %v, %v", rows, err)
	}
}
