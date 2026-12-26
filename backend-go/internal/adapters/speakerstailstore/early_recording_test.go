package speakerstailstore

import (
	"testing"
	"time"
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
