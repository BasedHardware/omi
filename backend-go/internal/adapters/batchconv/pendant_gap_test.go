package batchconv

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// TestPendantGapReplacesProvisionalTranscript publishes the words recovered from
// the same three regional packs by test_pendant_journal_playback.py.
func TestPendantGapReplacesProvisionalTranscript(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	const owner = "owner"
	user := db.Raw.Collection("users").Doc(owner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard", "private_cloud_sync_enabled": true}); err != nil {
		t.Fatal(err)
	}
	start := time.Unix(1000, 0).UTC()
	target := user.Collection("conversations").Doc("cid")
	provisional := func(id, text string, left, right float64) any {
		return map[string]any{"id": id, "text": text, "start": left, "end": right, "speaker": "SPEAKER_00", "speaker_id": int64(4), "is_user": false, "person_id": nil}
	}
	if _, err := target.Set(ctx, map[string]any{
		"id": "cid", "record_lane_owner": "batch_live_v1", "source": "omi", "status": "completed",
		"started_at": start, "created_at": start, "finished_at": start.Add(2 * time.Second), "record_audio_closed": true,
		"data_protection_level": "standard", "private_cloud_sync_enabled": true, "sync_content_revision": int64(3),
		"transcript_segments": []any{provisional("old-a", "We", 0, 0.5), provisional("old-c", "the keys", 1, 2)},
	}); err != nil {
		t.Fatal(err)
	}

	raw, err := os.ReadFile("../playbackworker/testdata/pendant_gap_words.json")
	if err != nil {
		t.Fatal(err)
	}
	var tokens []struct {
		Word      string     `json:"word"`
		Timestamp [2]float64 `json:"timestamp"`
		Speaker   string     `json:"speaker"`
	}
	if err = json.Unmarshal(raw, &tokens); err != nil {
		t.Fatal(err)
	}
	media := rules.AssignmentMedia{
		OwnerID: owner, SegmentID: "unit", BatchSegmentID: "unit", CaptureAt: 1000, Duration: 2,
		AudioSeconds: 2, TimingStore: "batch", Language: "en", Provider: "parakeet",
		Turns: []rules.AssignmentTurn{{Speaker: "SPEAKER_00", Start: 0, End: 2}},
	}
	for _, token := range tokens {
		media.Words = append(media.Words, rules.AssignmentWord{
			Text: token.Word, Speaker: token.Speaker, Start: token.Timestamp[0], End: token.Timestamp[1],
		})
	}
	incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{Media: media, RecordOrigin: true,
		AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: urlUUID,
		Binding: rules.ProjectionBinding{Source: "omi", ClientDeviceID: "pendant", DataProtectionLevel: "standard"}})
	if err != nil {
		t.Fatal(err)
	}
	ops := map[string]int{}
	writer := testSessionWriter(t, db, ops)
	binding := RecordBinding{TargetID: "cid", SegmentIDs: []string{"unit"}, Native: true}
	plan, err := writer.ReplaceRecord(ctx, queuetest.Admitting(t, owner), RecordRequest{Plan: RecordPlanInput{
		OwnerID: owner, Binding: binding, Span: RecordSpan(binding, RecordUnit{CaptureAt: media.CaptureAt, Duration: media.Duration}),
		Incoming: incoming, Now: start.Add(time.Hour), ArrivalAt: start.Add(time.Hour),
		Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
	}})
	if err != nil || plan.ConversationID != "cid" || ops["record/write"] != 1 {
		t.Fatalf("replace: %s %v %v", plan.ConversationID, ops, err)
	}
	snap, err := target.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	logical, err := decode(writer.Codec, owner, snap.Data())
	if err != nil {
		t.Fatal(err)
	}
	var texts []string
	for _, segment := range asSegments(logical[transcriptField]) {
		row := asMap(segment)
		if row["id"] == "old-a" || row["id"] == "old-c" {
			t.Fatalf("provisional segment survived: %v", row)
		}
		texts = append(texts, value[string](row, "text"))
	}
	if strings.Join(texts, " ") != "We found the keys" {
		t.Fatalf("replacement transcript: %v", texts)
	}
}
