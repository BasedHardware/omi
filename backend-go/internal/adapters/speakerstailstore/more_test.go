package speakerstailstore

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestConcurrentSettings(t *testing.T) {
	b := open(t)
	b.seed(t)
	off := false
	done := make(chan error, 2)
	for _, p := range []api.Patch{{SaveOtherVoiceProfiles: &off}, {SpeakerTagPromptsEnabled: &off}} {
		go func() {
			c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: b.uid}})
			_, err := b.store.Settings(t.Context(), c, p)
			done <- err
		}()
	}
	for range 2 {
		if err := <-done; err != nil {
			t.Error(err)
		}
	}
	user := b.read(t, "users/"+b.uid)
	if user[profiles] != false || user[prompts] != false || user[privacyVersion] != int64(2) {
		t.Fatal("lost concurrent patch")
	}
}

func TestEmptyListAndDisabledRename(t *testing.T) {
	b := open(t)
	b.request(t, 2, "", "", 200, "no_candidates")
	b.request(t, 2, "", "", 200, b.store.Clock.Now().Add(2*time.Hour).Format(time.RFC3339))
	r := api.Unit(api.Ports{Speakers: b.store, RenameDisabled: true}).Routes[8]
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: b.uid}})
	_, err := r.Handle(t.Context(), c, apix.Input{Path: func(string) string { return "c" }, Body: []byte(renameBody)})
	if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 409 || e.Detail != "recording_speaker_rename_disabled" {
		t.Fatal(err)
	}
}

func TestJournalOwnerIsolation(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 10, registration(), "", 200, "replay")
	b.uid += "second"
	b.seed(t)
	b.request(t, 11, putBody(), "", 409, "held")
	if b.svc.packs != 0 {
		t.Fatal("cross-owner pack")
	}
	b.put(t, "users/"+b.uid, row{"private_cloud_sync_enabled": false})
	b.request(t, 9, "", "", 403, "journal_unavailable")
}

func TestLegacyRecordingCoverage(t *testing.T) {
	b := open(t)
	for _, id := range []string{"c", "sibling"} {
		m := row{"external_data": row{"recording_origin_id": "source"}, "transcript_segments": []row{{"id": "l", "speaker_id_scope": "scope", "speaker": "SPEAKER_3"}}}
		if id == "c" {
			m["recording_speaker_scopes"] = []string{"scope"}
			m["recording_speaker_scopes_at_creation"] = true
		}
		b.put(t, "users/"+b.uid+"/conversations/"+id, m)
	}
	b.request(t, 7, "", "", 200, "sibling")
	b.request(t, 8, `{"voice":{"speaker_id_scope":"scope","stream_speaker":"SPEAKER_03"},"is_user":true}`, "", 200, `"coverage":"partial"`)
}

func TestSpeakerViewUsesSharedConversationCheck(t *testing.T) {
	// A marker can carry the document id or the stored id.
	for _, stored := range []string{"other", "older-id"} {
		t.Run(stored, func(t *testing.T) {
			b := open(t)
			root := "users/" + b.uid
			for id, storedID := range map[string]string{"c": "c", "neighbour": "neighbour", "other": stored} {
				b.put(t, root+"/conversations/"+id, row{
					"id": storedID, "recording_speaker_scopes": []string{"scope"}, "recording_speaker_scopes_at_creation": true,
					"transcript_segments": []row{{"id": "l", "speaker_id_scope": "scope", "speaker": "SPEAKER_3", "text": "line of " + id}},
				})
			}
			b.request(t, 7, "", "", 200, "line of other")
			b.put(t, root+"/deleted_conversations/"+stored, row{"conversation_id": stored})
			raw, err := json.Marshal(b.request(t, 7, "", "", 200, `"coverage":"partial"`).Body)
			if err != nil {
				t.Fatal(err)
			}
			body := string(raw)
			if strings.Contains(body, "other") || !strings.Contains(body, "line of c") || !strings.Contains(body, "line of neighbour") {
				t.Fatal("unexpected set of conversations in the view")
			}
			rename := `{"voice":{"speaker_id_scope":"scope","stream_speaker":"SPEAKER_03"},"is_user":true}`
			b.request(t, 8, rename, "", 200, `"applied_count":2`)
			if b.read(t, root+"/conversations/other")["manual_speaker_assignments"] != nil {
				t.Fatal("unexpected edit outside the view")
			}
			b.put(t, root+"/conversations/c", row{"id": "older-c", "transcript_segments": []row{}})
			b.put(t, root+"/deleted_conversations/older-c", row{"conversation_id": "older-c"})
			b.request(t, 7, "", "", 404, "")
			b.request(t, 8, rename, "", 404, "")
		})
	}
}

func TestPromptsUseSharedConversationCheck(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.put(t, "users/"+b.uid+"/conversations/other", row{"created_at": b.store.Clock.Now(), "transcript_segments": []row{{"id": "s", "text": "line"}}})
	b.put(t, "users/"+b.uid+"/deleted_conversations/other", row{"conversation_id": "other"})
	b.request(t, 2, "", "owner_excerpt=true", 200, "issued")
	b.put(t, "users/"+b.uid+"/deleted_conversations/c", row{"conversation_id": "c"})
	b.request(t, 2, "", "owner_excerpt=true", 200, "no_candidates")
}

func TestNewPersonAndSkip(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 3, `{"prompt_id":"issued","kind":"identify","origin":"unnamed","conversation_id":"c","speaker_id":2,"segment_ids":["s"],"answer":"new_person","name":"Robin"}`, "", 200, "person_not_enrolled")
	b.request(t, 3, `{"prompt_id":"p2","kind":"identify","origin":"unnamed","conversation_id":"c","speaker_id":2,"segment_ids":["s"],"answer":"skip"}`, "", 200, "skipped")
	if b.svc.deleted != 1 {
		t.Fatal("skip applied a label")
	}
	b.request(t, 7, "", "", 200, `"is_user":false`)
}
