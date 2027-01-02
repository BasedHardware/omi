package convwritestore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestCorrection(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"client_processing": row{"transcript_sha256": "stale"}})
	f.send(t, "PATCH", "id/segments/text", `{"segment_id":"d","text":"missing"}`, 404)
	for _, text := range []string{" corrected ", "corrected", "final"} {
		f.send(t, "PATCH", "id/segments/text", `{"segment_id":"a","text":"`+text+`"}`, 200)
	}
	m := f.read(t, "id")
	sections := list(obj(m["structured"])["sections"])
	if obj(list(m["transcript_segments"])[0])["text"] != "one" || m["client_processing"] != nil || len(list(obj(sections[0])["source_segment_ids"])) != 0 {
		t.Fatal("raw speech or invalidation")
	}
	overlay := obj(m["transcript_correction_overlay"])
	raw, err := json.Marshal(overlay)
	if err != nil || strings.Contains(string(raw), "corrected") {
		t.Fatal("plaintext overlay")
	}
	entries, err := f.store.entries("owner", overlay)
	if err != nil || len(entries) != 2 || entries[1]["before"] != "corrected" || len(list(entries[1]["depends_on"])) != 1 {
		t.Fatal(err, entries)
	}
	journals, err := f.bench.Raw.Collection("users/owner/review_changes").Documents(t.Context()).GetAll()
	if err != nil || len(journals) != 2 || obj(journals[0].Data()["change"])["review_encrypted_v1"] == nil {
		t.Fatal(err, len(journals))
	}
	out := f.send(t, "PATCH", "id/segments/0/assign?assign_type=person_id&value=p", "", 200)
	v := obj(list(out["transcript_segments"])[0])
	if v["text"] != "final" || v["original_text"] != "one" || v["person_id"] != "p" || out["manual_speaker_assignments"] != nil {
		t.Fatal(out)
	}
	if obj(list(f.read(t, "id")["transcript_segments"])[0])["text"] != "one" {
		t.Fatal("persisted projection")
	}
}

func TestSpeaker(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"client_processing": row{"title": "old"}})
	for _, tc := range []struct {
		path, body string
		code       int
	}{
		{"segments/-1/assign?assign_type=is_user", "", 404},
		{"segments/x/assign?assign_type=is_user", "", 422},
		{"segments/0/assign?assign_type=bad", "", 400},
		{"assign-speaker/1?assign_type=is_user&start=1", "", 422},
		{"assign-speaker/1?assign_type=is_user&start=0&end=0", "", 409},
		{"assign-speaker/1?assign_type=is_user&start=1&end=2", "", 404},
		{"assign-speaker/1?assign_type=is_user", `{"assign_type":"ignored","segment_ids":["c"]}`, 409},
		{"segments/assign-bulk", `{"segment_ids":["a","absent"],"assign_type":"person_id","value":"p"}`, 409},
		{"segments/assign-bulk", `{"segment_ids":[],"assign_type":"is_user"}`, 404},
	} {
		t.Run(tc.path, func(t *testing.T) { f.send(t, "PATCH", "id/"+tc.path, tc.body, tc.code) })
	}
	if len(f.ports.effects) > 0 || f.read(t, "id")["manual_speaker_assignments"] != nil {
		t.Fatal("partial assignment")
	}
	out := f.send(t, "PATCH", "id/assign-speaker/1?assign_type=is_user&value=1&start=0&end=1", "", 200)
	segments := list(out["transcript_segments"])
	if obj(segments[0])["is_user"] != true || obj(segments[1])["is_user"] == true || out["client_processing"] != nil {
		t.Fatal(out)
	}
	f.send(t, "PATCH", "id/segments/assign-bulk", `{"assign_type":"person_id","value":"p","segment_ids":["a","a","#index:2"]}`, 200)
	if !slices.Equal(f.ports.ids, []string{"a", "c"}) {
		t.Fatal(f.ports.ids)
	}
	f.send(t, "PATCH", "id/assign-speaker/1?assign_type=not_a_person", "", 200)
	m := f.read(t, "id")
	receipt := obj(m["manual_speaker_assignments"])
	if f.ports.last.Train || number(receipt["generation"]) != 3 || obj(receipt["segments"])["a"] != nil || obj(obj(obj(receipt["speakers"])["1"])["rejection"])["kind"] != "not_a_person" {
		t.Fatal(receipt)
	}
	out = f.send(t, "PATCH", "id/segments/2/assign?assign_type=person_id&value=null", "", 200)
	if obj(list(out["transcript_segments"])[2])["person_id"] != nil {
		t.Fatal(out)
	}
}

func TestEncryptedAndBridge(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"data_protection_level": "enhanced"})
	f.seed(t, "old", row{"deleted": true, "sync_merged_into": "id"})
	f.send(t, "DELETE", "old/calendar-event", "", 404)
	f.send(t, "PATCH", "old/segments/1/assign?assign_type=person_id&value=p", "", 200)
	m := f.read(t, "id")
	if str(m["transcript_segments"]) == "" || str(m["manual_speaker_assignments"]) == "" || f.ports.last.ID != "id" {
		t.Fatal("enhanced bridge")
	}
	f.send(t, "PATCH", "id/segments/0/assign?assign_type=is_user&value=true", "", 200)
	r, err := f.store.receipt("owner", f.read(t, "id"))
	if err != nil || number(r["generation"]) != 2 {
		t.Fatal(err, r)
	}
	f.seed(t, "loop", row{"deleted": true, "sync_merged_into": "loop"})
	f.send(t, "PATCH", "loop/segments/0/assign?assign_type=is_user", "", 404)
}

func TestAdmission(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "a", row{"started_at": time.Unix(0, 0), "finished_at": time.Unix(100, 0), "discarded": true})
	f.seed(t, "b", row{"started_at": time.Unix(7300, 0)})
	f.send(t, "POST", "merge", `{"conversation_ids":["a","a"]}`, 400)
	f.send(t, "POST", "merge", `{"conversation_ids":["a","absent"]}`, 404)
	out := f.send(t, "POST", "merge", `{"conversation_ids":["b","a"]}`, 200)
	if out["warning"] != "2.0h gap detected" || out["merged_conversation_id"] != "target" || !f.ports.last.Flag || f.ports.ids[0] != "b" {
		t.Fatal(out)
	}
	f.ports.fail = true
	f.send(t, "POST", "merge", `{"conversation_ids":["b","a"],"reprocess":false}`, 409)
	f.seed(t, "b", row{"status": "processing"})
	f.send(t, "POST", "merge", `{"conversation_ids":["b","a"]}`, 400)
	f.send(t, "POST", "a/reprocess?source=omi&app_id=x", "", 400)
	f.send(t, "POST", "a/reprocess?source=omi&language_code=fr", "", 200)
	if f.ports.last.Language != "fr" || f.ports.last.Source != "omi" {
		t.Fatal("lost options")
	}
	f.seed(t, "b", row{"finalization_engine": "go"})
	f.send(t, "POST", "b/reprocess", "", 409)
	f.send(t, "POST", "a/share-email", `{"recipient_emails":[" A@B.co ","a@b.co","bad"]}`, 200)
	if !slices.Equal(f.ports.ids, []string{"a@b.co"}) {
		t.Fatal(f.ports.ids)
	}
}

func TestCalendarAndGroup(t *testing.T) {
	f := open(t, nil)
	group := row{"id": "g", "members": []any{row{"id": "a"}, row{"id": "b"}}}
	for _, id := range []string{"a", "b"} {
		f.seed(t, id, row{"capture_group": group})
	}
	f.send(t, "POST", "a/calendar-event", `{"event_id":"matched"}`, 200)
	f.send(t, "POST", "a/calendar-event/auto-link", "", 200)
	if obj(f.read(t, "a")["calendar_event"])["event_id"] != "matched" {
		t.Fatal("calendar link")
	}
	f.send(t, "DELETE", "a/calendar-event", "", 200)
	if v, ok := f.read(t, "a")["calendar_event"]; !ok || v != nil {
		t.Fatal("unlink must store null")
	}
	for _, expected := range []string{"ok", "unchanged"} {
		out := f.send(t, "POST", "a/capture-group/separate", "", 200)
		if out["status"] != expected {
			t.Fatal(out)
		}
	}
	if f.read(t, "b")["capture_group"] != nil || list(f.read(t, "a")["capture_group_exclusions"])[0] != "b" {
		t.Fatal("group")
	}
}

func TestLeavingAGroupDropsAnEarlyRecording(t *testing.T) {
	f := open(t, nil)
	group := row{"id": "g", "members": []any{row{"id": "a"}, row{"id": "b"}, row{"id": "c"}, row{"id": "early"}}}
	for _, id := range []string{"a", "b", "c"} {
		f.seed(t, id, row{"capture_group": group})
	}
	f.seed(t, "early", row{"capture_group": group, "pre_pairing_quarantined": true})
	f.send(t, "POST", "a/capture-group/separate", "", 200)
	var left []string
	for _, member := range list(obj(f.read(t, "b")["capture_group"])["members"]) {
		left = append(left, str(obj(member)["id"]))
	}
	if !slices.Equal(left, []string{"b", "c"}) {
		t.Fatal(left)
	}
}

func TestDelete(t *testing.T) {
	for _, outcome := range []string{"tombstoned", "accepted_deferred", "held_deferred"} {
		t.Run(outcome, func(t *testing.T) {
			f := open(t, nil)
			start := time.Unix(90, 0).UTC()
			f.seed(t, "id", row{"started_at": start, "sync_merged_from": []string{"donor"}})
			part := "users/owner/conversations/id/transcript_parts/live"
			if _, err := f.bench.Raw.Doc(part).Set(t.Context(), row{"blob": []byte("part")}); err != nil {
				t.Fatal(err)
			}
			f.ports.outcome = outcome
			out := f.send(t, "DELETE", "id?cascade=true", "", 204)
			if f.bench.Exists(t, part) != (outcome != "tombstoned") {
				t.Fatalf("transcript part kept=%t after %s", f.bench.Exists(t, part), outcome)
			}
			if out["outcome"] != outcome || !f.bench.Exists(t, "users/owner/deleted_conversations/id") || !f.bench.Exists(t, "users/owner/test_obligations/id") {
				t.Fatal(out)
			}
			marker, err := f.bench.Raw.Doc("users/owner/deleted_conversations/id").Get(t.Context())
			if err != nil || marker.Data()["started_at"] != start || marker.Data()["has_merged_sources"] != true || marker.Data()["sync_merged_from"] != nil {
				t.Fatalf("missing or excessive merge evidence: %v", err)
			}
			if f.read(t, "id")["deleted"] != true {
				t.Fatal("the row outlived its marker")
			}
			if outcome == "tombstoned" {
				if !slices.Equal(f.ports.effects, []string{"frames", "conversation-vectors", "gcs-audio", "task-vectors"}) {
					t.Fatal(f.ports.effects)
				}
			} else if len(f.ports.effects) > 0 {
				t.Fatal("deferred cleanup ran")
			}
			f.send(t, "DELETE", "id/calendar-event", "", 404)
		})
	}
	f := open(t, nil)
	f.ports.fail = true
	f.seed(t, "stopped", nil)
	f.send(t, "DELETE", "stopped", "", 503)
	if f.read(t, "stopped")["deleted"] != true {
		t.Fatal("a purge that stopped left the row visible")
	}
	f.ports.fail = false
	if f.send(t, "DELETE", "stopped", "", 204)["outcome"] != "tombstoned" {
		t.Fatal("a repeat must finish the purge of a hidden row")
	}
	f.ports.fail, f.ports.effects = true, nil
	f.send(t, "DELETE", "gone", "", 503)
	if !f.bench.Exists(t, "users/owner/deleted_conversations/gone") || slices.Contains(f.ports.effects, "gcs-audio") {
		t.Fatal("purge failure lost intent")
	}
	if f.send(t, "DELETE", "gone", "", 204)["outcome"] != "already_deleted" {
		t.Fatal("repeat")
	}
}

// A row at the document limit has no room for one more field.
func TestDeleteOfAFullRow(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "full", row{"right": strings.Repeat("x", 500<<10)})
	m := f.read(t, "full")
	fill := func(size int) error {
		m["left"] = strings.Repeat("x", size)
		_, err := f.bench.Raw.Doc("users/owner/conversations/full").Set(t.Context(), m)
		return err
	}
	low, high := 500<<10, 600<<10
	for low+1 < high {
		if middle := (low + high) / 2; fill(middle) == nil {
			low = middle
		} else {
			high = middle
		}
	}
	if err := fill(low); err != nil {
		t.Fatal(err)
	}
	f.ports.outcome = "held_deferred"
	f.send(t, "DELETE", "full", "", 503)
	if m = f.read(t, "full"); m["structured"] == nil || m["transcript_segments"] == nil {
		t.Fatal("a held delete dropped content")
	}
	f.ports.outcome = "tombstoned"
	f.send(t, "DELETE", "full", "", 204)
	m = f.read(t, "full")
	if m["deleted"] != true || m["structured"] != nil || m["transcript_segments"] != nil || !f.bench.Exists(t, "users/owner/deleted_conversations/full") {
		t.Fatal("the row is not hidden with its marker")
	}
}

// No change reaches a withdrawn recording or one with the pre-pairing mark; only the owner's own deletion does.
func TestAnEarlyRecordingIsNotThere(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "later", row{"status": "completed"})
	for id, mark := range map[string]row{"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"withdrawn": {"v3_owner_deleted": true}, "withdrawn-at": {"v3_owner_deleted": time.Now()}, "erased": {"v3_text_erased": true}} {
		mark["is_locked"], mark["transcript_segments"] = true, []any{row{"id": "a", "text": "private"}}
		f.seed(t, id, mark)
		before := f.read(t, id)
		for _, r := range [][3]string{
			{"DELETE", "calendar-event"}, {"POST", "calendar-event", `{"event_id":"e"}`}, {"POST", "calendar-event/auto-link"},
			{"POST", "capture-group/separate"}, {"PATCH", "action-items", `{"items_idx":[0],"values":[true]}`},
			{"PATCH", "action-items/0", `{"old_description":"a","description":"b"}`}, {"DELETE", "action-items", `{"description":"a","completed":false}`},
			{"PATCH", "segments/text", `{"segment_id":"a","text":"b"}`}, {"PATCH", "segments/0/assign?assign_type=is_user&value=true"},
			{"PATCH", "assign-speaker/0?assign_type=is_user&value=true"}, {"PATCH", "segments/assign-bulk", `{"assign_type":"is_user","value":"true","segment_ids":["a"]}`},
			{"POST", "reprocess"}, {"POST", "share-email", `{"recipient_emails":["a@example.com"]}`},
		} {
			f.send(t, r[0], id+"/"+r[1], r[2], 404)
		}
		f.send(t, "POST", "merge", `{"conversation_ids":["later","`+id+`"]}`, 404)
		if d := f.read(t, id); fmt.Sprint(d) != fmt.Sprint(before) {
			t.Fatal(d)
		}
	}
	if len(f.ports.effects) > 0 {
		t.Fatal(f.ports.effects)
	}
}

func TestOwnershipAndFence(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "locked", row{"is_locked": true})
	f.seed(t, "deleted", row{"deleted": true})
	f.seed(t, "recording", row{"recording": true})
	if _, err := f.bench.Raw.Doc("users/other/conversations/shared").Set(t.Context(), row{"visibility": "public", "owner_uid": "other"}); err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"shared", "deleted", "recording"} {
		f.send(t, "DELETE", id+"/calendar-event", "", 404)
		f.send(t, "POST", id+"/reprocess", "", 404)
	}
	f.send(t, "DELETE", "locked/calendar-event", "", 402)
	f.seed(t, "id", row{"calendar_event": row{"event_id": "keep"}})
	f.bench.Mark(t, "owner", row{"wipe_status": "pending"})
	f.send(t, "DELETE", "id/calendar-event", "", 409)
	if len(f.ports.effects) > 0 || obj(f.read(t, "id")["calendar_event"])["event_id"] != "keep" {
		t.Fatal("write escaped fence")
	}
	ctx, cancel := context.WithCancel(t.Context())
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	cancel()
	if _, err := f.store.Execute(ctx, c, request{ID: "id", Action: "unlink"}); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	w := httptest.NewRecorder()
	f.h.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), "DELETE", "/v1/conversations/id/calendar-event", strings.NewReader("")))
	if w.Code != 401 {
		t.Fatal(w.Code)
	}
}

func TestConcurrentCorrections(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", nil)
	store := f.store
	store.Effects = nil
	ctx := t.Context()
	results := make(chan error, 2)
	for _, id := range []string{"a", "b"} {
		go func() {
			call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})

			_, err := store.Execute(ctx, call, request{Action: "text", ID: "id", SegmentID: id, Text: "new-" + id})
			results <- err
		}()
	}
	for range 2 {
		if err := <-results; err != nil {
			t.Error(err)
		}
	}
	m := f.read(t, "id")
	entries, err := store.entries("owner", obj(m["transcript_correction_overlay"]))
	if err != nil || len(entries) != 2 {
		t.Fatal("lost a correction", err)
	}
}

func TestStarredProjection(t *testing.T) {
	f := open(t, nil)
	f.seed(t, "id", row{"record_lane_owner": "batch_sync_v1", "structured": row{"title": "Discussion notes"}, "transcript_segments": []any{}})
	out := f.metadata(t, request{ID: "id", Action: "starred", Flag: true}, 200)
	shown := obj(out["conversation"])
	if shown["status"] != "completed" || obj(shown["structured"])["title"] != "" || obj(f.read(t, "id")["structured"])["title"] != "Discussion notes" {
		t.Fatal(out)
	}
}
