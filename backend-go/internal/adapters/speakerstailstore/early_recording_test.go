package speakerstailstore

import (
	"encoding/json"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// "Who is this?" never plays a voice from a recording with the pre-pairing mark.
func TestPromptsSkipAnEarlyRecording(t *testing.T) {
	b := open(t)
	b.seed(t)
	now := b.store.Clock.Now()
	b.put(t, "users/"+b.uid, row{"private_cloud_sync_enabled": true, "store_recording_permission": true})
	recorded := now.Add(-24 * time.Hour)
	b.put(t, "users/"+b.uid+"/conversations/c", row{
		"id": "c", "created_at": recorded, "started_at": recorded, "finished_at": recorded, "pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture",
		"transcript_segments": []row{{"id": "s", "speaker_id": 2, "text": "hello", "start": 0, "end": 1}},
	})
	out := b.request(t, 2, "", "owner_excerpt=true", 200, "")
	if b.svc.selected != 0 {
		t.Fatal(out)
	}
}

func TestSpeakerViewLeavesOutAnEarlyRecording(t *testing.T) {
	b := open(t)
	root := "users/" + b.uid + "/conversations/"
	put := func(id string, mark row) {
		data := row{
			"id": id, "recording_speaker_scopes": []string{"scope"}, "recording_speaker_scopes_at_creation": true,
			"transcript_segments": []row{{"id": "l", "speaker_id_scope": "scope", "speaker": "SPEAKER_3", "is_user": false, "start": 0, "end": 1, "text": "line of " + id}},
		}
		maps.Copy(data, mark)
		b.put(t, root+id, data)
	}
	put("c", nil)
	put("other", nil)
	b.request(t, 7, "", "", 200, "line of other")
	put("other", row{"pre_pairing_quarantined": true})
	raw, err := json.Marshal(b.request(t, 7, "", "", 200, `"coverage":"partial"`).Body)
	if err != nil {
		t.Fatal(err)
	}
	if body := string(raw); strings.Contains(body, "other") || !strings.Contains(body, "line of c") {
		t.Fatal("unexpected set of conversations in the view")
	}
	b.request(t, 8, `{"voice":{"speaker_id_scope":"scope","stream_speaker":"SPEAKER_03"},"is_user":true}`, "", 200, `"applied_count":1`)
	if b.read(t, root+"other")["manual_speaker_assignments"] != nil {
		t.Fatal("unexpected edit outside the view")
	}
}

// None of the voice routes finds a recording with the mark by its id.
func TestAnEarlyRecordingIsNotThere(t *testing.T) {
	b := open(t)
	b.seed(t)
	path := "users/" + b.uid + "/conversations/c"
	for _, mark := range []row{{"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		before := b.read(t, path)
		delete(before, "pre_pairing_quarantined")
		maps.Copy(before, mark)
		b.put(t, path, before)
		b.request(t, 0, rejectBody, "", 404, "")
		b.request(t, 3, answerBody, "", 404, "")
		b.request(t, 4, "", clipQuery, 404, "")
		b.request(t, 7, "", "", 404, "")
		b.request(t, 8, renameBody, "", 404, "")
		if after := b.read(t, path); len(after) != len(before) || after["manual_speaker_assignments"] != nil {
			t.Fatal("changed")
		}
	}
}

// "Who is this?" plays nothing from a withdrawn recording.
func TestRecentLeavesOutAWithdrawnRecording(t *testing.T) {
	now := time.Now()
	for id, tc := range map[string]struct {
		value any
		want  int
	}{"flag": {true, 0}, "stamp": {now, 0}, "unset": {false, 1}, "null": {nil, 1}} {
		rows := []docstore.ScanRow{{Path: "users/u/conversations/" + id, Fields: row{"started_at": now, "v3_owner_deleted": tc.value}}}
		if got := recent(rows, nil, now.Add(-time.Hour)); len(got) != tc.want {
			t.Errorf("%s: %v", id, got)
		}
	}
}
