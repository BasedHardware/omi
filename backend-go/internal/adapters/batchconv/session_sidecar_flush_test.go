package batchconv

import (
	"encoding/json"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A long multipart conversation holds more speaker sidecars than one inline transcript may
// (256), each part within Python's per-part limits. A Go session flush keeps every one of them:
// the flush tells the encoder the transcript is in parts.
func TestFlushKeepsSidecarsOfAMultipartConversation(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	writer := testSessionWriter(t, db, map[string]int{})
	const owner, cid = testSessionOwner, "long-multipart"
	origin := time.Unix(1_000, 0).UTC()
	segments := make([]any, 300)
	for i := range segments {
		id := fmt.Sprintf("s%04d", i)
		record, err := json.Marshal(map[string]any{"id": id, "values": map[string]any{
			"provider_speaker": map[string]any{"id": 1, "scope": "final:batch:fixture", "provider": "deepgram", "timing_store": "batch"}}})
		if err != nil {
			t.Fatal(err)
		}
		sealed, err := writer.Codec.Seal(owner, record)
		if err != nil {
			t.Fatal(err)
		}
		segments[i] = map[string]any{"id": id, "text": "words", "speaker": "SPEAKER_00", "speaker_id": json.Number("0"),
			"is_user": false, "start": json.Number(fmt.Sprintf("%d.0", i)), "end": json.Number(fmt.Sprintf("%d.5", i)), groupingField: sealed}
	}
	stored, err := transcriptparts.Prepare(writer.Codec, owner, cid, segments, nil, writer.Clock.Now())
	if err != nil {
		t.Fatal(err)
	}
	for key, blob := range stored.Blobs {
		if _, err = db.Raw.Doc("users/"+owner+"/conversations/"+cid+"/transcript_parts/"+key).Set(ctx, map[string]any{"blob": blob}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err = db.Raw.Doc("users/"+owner).Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	if _, err = db.Raw.Doc("users/"+owner+"/conversations/"+cid).Set(ctx, map[string]any{
		"id": cid, "uid": owner, "sync_batch_session_id": "session", "status": "processing", "data_protection_level": "standard",
		"started_at": origin, "finished_at": origin.Add(300 * time.Second), "created_at": origin, "deleted": false,
		"transcript_segments": manifestValue(stored.Manifest), "transcript_segments_compressed": true, "has_content": true,
		transcriptparts.PresentField: true, transcriptparts.TrackedField: transcriptparts.Tracked(stored.Live),
	}); err != nil {
		t.Fatal(err)
	}
	row := session.Session{UID: owner, ID: "session", ConversationID: cid, CaptureStart: float64(origin.Unix()), Revision: 1, Kind: session.ExternalUpload}
	row.Metadata.ClientDeviceID, row.Metadata.Source = "ios_01234567", "omi"
	if err = writer.Flush(ctx, queuetest.Admitting(t, owner), row, []session.Chunk{sessionResult(row, float64(origin.Unix())+400, "later")}); err != nil {
		t.Fatal(err)
	}
	snap, err := db.Raw.Doc("users/" + owner + "/conversations/" + cid).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	m, err := transcriptparts.Parse(cid, snap.Data()["transcript_segments"])
	if err != nil {
		t.Fatal(err)
	}
	parts, err := db.Raw.Collection("users/" + owner + "/conversations/" + cid + "/transcript_parts").Documents(ctx).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	blobs := map[string][]byte{}
	for _, doc := range parts {
		if blob, isBytes := doc.Data()["blob"].([]byte); isBytes {
			blobs[doc.Ref.ID] = blob
		}
	}
	after, err := m.Load(writer.Codec, owner, blobs)
	if err != nil {
		t.Fatal(err)
	}
	kept := 0
	for _, item := range after {
		if _, sealed := asMap(item)[groupingField]; sealed {
			kept++
		}
	}
	if len(after) <= len(segments) || kept != len(segments) {
		t.Fatalf("after a flush %d of %d stored sidecars remain in %d segments", kept, len(segments), len(after))
	}
}

// manifestValue is a manifest as Firestore stores it.
func manifestValue(manifest map[string]any) map[string]any {
	out := map[string]any{}
	for key, value := range manifest {
		switch v := value.(type) {
		case []string:
			list := make([]any, len(v))
			for i, item := range v {
				list[i] = item
			}
			out[key] = list
		default:
			out[key] = value
		}
	}
	return out
}
