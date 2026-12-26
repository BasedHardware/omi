package batchconv

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionNativeBounds(t *testing.T) {
	for _, tc := range []struct {
		name               string
		start, end, finish float64
		closed             bool
		lane               string
		kind               session.Kind
		want               bool
	}{
		{"exact", 100, 102, 102, true, "batch_live_v1", session.ExternalUpload, true},
		{"past finish", 101, 102.000001, 102, true, "batch_live_v1", session.ExternalUpload, false},
		{"earlier start", 99, 101, 102, true, "batch_live_v1", "", false},
		{"unknown finish", 101, 103, 0, true, "batch_live_v1", "", false},
		{"open", 101, 103, 102, false, "batch_live_v1", "", true},
		{"open earlier start", 99, 101, 102, false, "batch_live_v1", "", true},
		{"ordinary", 99, 103, 102, true, "", session.ExternalUpload, true},
		{"wal", 99, 103, 102, true, "batch_live_v1", session.WAL, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			doc := map[string]any{"started_at": partTime(100), "record_lane_owner": tc.lane, "record_audio_closed": tc.closed}
			if tc.finish != 0 {
				doc["finished_at"] = partTime(tc.finish)
			}
			row := session.Session{Kind: tc.kind, CaptureStart: tc.start, CaptureEnd: tc.end}
			if got := liveOverlap(doc, row) && !outsideNative(doc, row); got != tc.want {
				t.Fatalf("live overlap = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestSessionNativeAssignment(t *testing.T) {
	for _, tc := range []struct {
		name             string
		named, contained bool
	}{
		{"named overflow", true, false}, {"device overflow", false, false},
		{"named contained", true, true}, {"device contained", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			writer := testSessionWriter(t, db, map[string]int{})
			a := queuetest.Admitting(t, testSessionOwner)
			row := session.Session{UID: testSessionOwner, ID: "sync", CaptureStart: 101, CaptureEnd: 501, Revision: 1, Kind: session.ExternalUpload}
			row.Metadata.ClientDeviceID = "ios_01234567"
			if tc.named {
				row.Metadata.ConversationID = "native"
			}
			if tc.contained {
				row.CaptureEnd = 102
			}
			native := user.Collection("conversations").Doc("native")
			before, err := native.Set(ctx, map[string]any{
				"id": "native", "started_at": partTime(100), "finished_at": partTime(102), "recorded_end": partTime(101.5),
				"record_lane_owner": "batch_live_v1", "record_audio_closed": true, "server_batch_audio_end": 102.0,
				"recording": true, "is_locked": true, "client_device_id": row.Metadata.ClientDeviceID, "data_protection_level": "standard",
			})
			if err != nil {
				t.Fatal(err)
			}
			if !tc.named {
				id, matchErr := writer.MatchDevice(ctx, a, row)
				if matchErr != nil || (id == "native") != tc.contained {
					t.Fatalf("match: %q %v", id, matchErr)
				}
				row.DeviceTarget = &id
			}
			target, err := writer.Initialize(ctx, a, row)
			if err != nil || target.Live != tc.contained {
				t.Fatalf("initialize: %+v %v", target, err)
			}
			if tc.contained {
				if target.ID != "native" {
					t.Fatalf("lost native binding: %+v", target)
				}
				return
			}
			recovered, err := writer.Recover(ctx, a, row)
			if err != nil || target.ID != row.ID || recovered.ID != row.ID || recovered.Live {
				t.Fatalf("recover: %+v %v", recovered, err)
			}
			row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
			row.FirstFlush = true
			chunks := []session.Chunk{sessionResult(row, 101, "first"), sessionResult(row, 500, "last")}
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			row.CaptureEnd, row.Revision, row.FirstFlush = 601, 2, false
			chunks = append(chunks, sessionResult(row, 600, "later"))
			for range 2 {
				if err = writer.Flush(ctx, a, row, chunks); err != nil {
					t.Fatal(err)
				}
			}
			ref := user.Collection("conversations").Doc(row.ID)
			snap, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			logical, err := decode(writer.Codec, row.UID, snap.Data())
			if err != nil {
				t.Fatal(err)
			}
			segments := asSegments(logical[transcriptField])
			if !truthy(logical["is_locked"]) || !value[time.Time](logical, "started_at").Equal(partTime(101)) || !value[time.Time](logical, "finished_at").Equal(partTime(601)) ||
				len(segments) != 3 {
				t.Fatalf("incomplete standalone session: %v", logical)
			}
			for i, text := range []string{"First", "Last", "Later"} {
				part := asMap(segments[i])
				if value[string](part, "text") != text || oracleNumber(part, "start") != chunks[i].CaptureStart-row.CaptureStart {
					t.Fatalf("wrong speech or placement: %v", part)
				}
			}
			after, err := native.Get(ctx)
			if err != nil || !after.UpdateTime.Equal(before.UpdateTime) {
				t.Fatalf("native row changed: %v", err)
			}
			if _, err := ref.Delete(ctx); err != nil {
				t.Fatal(err)
			}
			if _, err := writer.Recover(ctx, a, row); !errors.Is(err, session.ErrDeleted) {
				t.Fatalf("recover after deletion: %v", err)
			}
		})
	}
}

// Batch admission proves audio up to a closed recording's end. A session that joined inside the
// recording and then ran past it adds its words without moving that end.
func TestSessionKeepsClosedNativeEnd(t *testing.T) {
	for _, tc := range []struct {
		name, lane string
		closed     bool
		finish     float64
	}{
		{"closed native", "batch_live_v1", true, 102},
		{"open native", "batch_live_v1", false, 601},
		{"closed ordinary", "", true, 601},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := docstoretest.Open(t)
			ctx := t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			native := user.Collection("conversations").Doc("native")
			if _, err := native.Set(ctx, map[string]any{
				"id": "native", "started_at": partTime(100), "finished_at": partTime(102), "recording": true, "status": "completed",
				"record_lane_owner": tc.lane, "record_audio_closed": tc.closed, "data_protection_level": "standard",
			}); err != nil {
				t.Fatal(err)
			}
			writer := testSessionWriter(t, db, map[string]int{})
			a := queuetest.Admitting(t, testSessionOwner)
			row := session.Session{UID: testSessionOwner, ID: "sync", CaptureStart: 101, CaptureEnd: 102, Revision: 1, Kind: session.ExternalUpload}
			row.Metadata.ConversationID = "native"
			target, err := writer.Initialize(ctx, a, row)
			if err != nil || target.ID != "native" || !target.Live {
				t.Fatalf("initialize: %+v %v", target, err)
			}
			row.ConversationID, row.Protection, row.ConversationVersion, row.Live = target.ID, target.Protection, target.Version, target.Live
			row.FirstFlush = true
			chunks := []session.Chunk{sessionResult(row, 101, "first")}
			if err = writer.Flush(ctx, a, row, chunks); err != nil {
				t.Fatal(err)
			}
			row.CaptureEnd, row.Revision, row.FirstFlush = 601, 2, false
			if err = writer.Flush(ctx, a, row, append(chunks, sessionResult(row, 600, "later"))); err != nil {
				t.Fatal(err)
			}
			snap, err := native.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			logical, err := decode(writer.Codec, row.UID, snap.Data())
			if err != nil {
				t.Fatal(err)
			}
			if got := value[time.Time](logical, "finished_at"); !got.Equal(partTime(tc.finish)) {
				t.Fatalf("finished_at = %v, want %v", got, partTime(tc.finish))
			}
			segments := asSegments(logical[transcriptField])
			if len(segments) != 2 || !value[time.Time](logical, "started_at").Equal(partTime(100)) ||
				!value[time.Time](logical, "sync_recorded_end_at").Equal(partTime(601)) {
				t.Fatalf("incomplete recording: %v", logical)
			}
			for i, want := range []struct {
				text  string
				start float64
			}{{"First", 1}, {"Later", 500}} {
				if part := asMap(segments[i]); value[string](part, "text") != want.text || oracleNumber(part, "start") != want.start {
					t.Fatalf("wrong words or order: %v", segments)
				}
			}
		})
	}
}

func TestSessionOverflowRejectsProtectionDowngrade(t *testing.T) {
	db := docstoretest.Open(t)
	ctx := t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	if _, err := user.Collection("conversations").Doc("native").Set(ctx, map[string]any{
		"record_lane_owner": "batch_live_v1", "record_audio_closed": true,
		"started_at": partTime(100), "finished_at": partTime(102), "data_protection_level": "enhanced",
	}); err != nil {
		t.Fatal(err)
	}
	writer := testSessionWriter(t, db, map[string]int{})
	row := session.Session{UID: testSessionOwner, ID: "sync", Kind: session.ExternalUpload, CaptureStart: 101, CaptureEnd: 103}
	row.Metadata.ConversationID = "native"
	if _, err := writer.Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row); !errors.Is(err, ErrPrivacy) {
		t.Fatalf("privacy: %v", err)
	}
	if db.Exists(t, "users/"+testSessionOwner+"/conversations/sync") {
		t.Fatal("created weaker placeholder")
	}
}
