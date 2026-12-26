package speakerstailstore

import (
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
)

const (
	rejectBody = `{"kind":"not_a_person"}`
	answerBody = `{"prompt_id":"issued","kind":"identify","origin":"unnamed","conversation_id":"c","speaker_id":2,"segment_ids":["s"],"answer":"person","person_id":"p"}`
	renameBody = `{"is_user":true,"selections":[{"conversation_id":"c","segment_ids":["s"],"speaker_id":2}]}`
	clipQuery  = "conversation_id=c&start=0&end=1"
)

func TestRejectRestore(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 0, rejectBody, "", 200, `"id":"c"`)
	if b.svc.deleted != 1 {
		t.Fatal("missing post-commit deletion")
	}
	path := "users/" + b.uid + "/conversations/c"
	receipt := object(b.read(t, path)["manual_speaker_assignments"])
	if integer(receipt["generation"]) != 1 {
		t.Fatal(receipt)
	}
	b.request(t, 5, "", "", 204, "")
	b.request(t, 5, "", "", 404, "Voice not found")
	receipt = object(b.read(t, path)["manual_speaker_assignments"])
	if integer(receipt["generation"]) != 2 || len(object(receipt["speakers"])) != 0 {
		t.Fatal(receipt)
	}
}

func TestRestorePreservesLaterDecisions(t *testing.T) {
	b := open(t)
	b.seed(t)
	path := "users/" + b.uid
	b.put(t, path+"/speaker_tag_prompts/state", row{"ignored_voices": row{"old-key": row{"conversation_id": "c", "speaker_id": 2, "assignment_generation": 4}}, "answered": row{api.PromptID("c", 2, "identify"): b.store.Clock.Now(), "other": b.store.Clock.Now()}})
	b.put(t, path+"/conversations/c", row{"manual_speaker_assignments": row{"generation": 5, "speakers": row{"2": row{"generation": 5, "person_id": "p"}}, "segments": row{"s": row{"generation": 3, "speaker_id": 2, "rejection": row{"kind": "not_a_person"}}}}})
	b.request(t, 5, "", "", 204, "")
	receipt := object(b.read(t, path+"/conversations/c")["manual_speaker_assignments"])
	if len(object(receipt["speakers"])) != 1 || receipt["segments"] != nil {
		t.Fatal(receipt)
	}
	answers := object(b.read(t, path+"/speaker_tag_prompts/state")["answered"])
	if len(answers) != 1 || answers["other"] == nil {
		t.Fatal(answers)
	}
}

func TestPromptsAndMatches(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 1, "", "", 200, "strong")
	b.request(t, 2, "", "owner_excerpt=true", 200, "issued")
	b.request(t, 3, answerBody, "", 200, "person_missed_known")
	b.request(t, 7, "", "", 200, `"person_id":"p"`)
	state := "users/" + b.uid + "/speaker_tag_prompts/state"
	if object(b.read(t, state)["answered"])["issued"] == nil {
		t.Fatal("no answer")
	}
	b.put(t, state, row{"last_shown_at": b.store.Clock.Now().Add(-21 * time.Hour), "consecutive_dismissals": 3})
	b.request(t, 2, "", "", 200, "cooldown")
}

func TestClipAccess(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 4, "", clipQuery, 200, "UklGR")
	b.request(t, 4, "", clipQuery+"&prompt_id=p", 409, "bounds")
	b.request(t, 4, "", clipQuery+"&prompt_id=p&evidence_id=e", 200, `"duration_seconds":1`)
	b.request(t, 4, "", "conversation_id=c&start=1&end=2", 404, "No audio")
	if b.svc.played != 1 || b.svc.clips != 3 {
		t.Fatal("playback binding")
	}
	b.put(t, "users/"+b.uid+"/deleted_conversations/c", row{"conversation_id": "c"})
	b.request(t, 4, "", clipQuery, 404, "")
	if b.svc.clips != 3 {
		t.Fatal("a clip was cut from a conversation that no longer exists")
	}
}

func TestSettingsInvalidation(t *testing.T) {
	b := open(t)
	b.seed(t)
	key := CacheKey(b.uid)
	if err := b.store.Redis.SetEX(t.Context(), key, "old", time.Minute); err != nil {
		t.Fatal(err)
	}
	b.request(t, 6, `{"save_other_voice_profiles":false,"speaker_tag_prompts_enabled":false,"source":"settings"}`, "", 200, `"save_other_voice_profiles":false`)
	if _, ok, err := b.store.Redis.Get(t.Context(), key); ok || err != nil {
		t.Fatal("cache retained", err)
	}
	root := "users/" + b.uid
	if b.read(t, root+"/people/p")["speaker_auto_enroll_pool"] != nil || b.read(t, root)[privacyVersion] != int64(1) {
		t.Fatal("privacy retraction")
	}
	b.request(t, 2, "", "", 200, "disabled")
}

func TestRecordingSelections(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 7, "", "", 200, `"stream_speaker":"SPEAKER_2"`)
	b.request(t, 8, strings.Replace(renameBody, `"s"`, `"missing"`, 1), "", 409, "stale_speaker")
	b.request(t, 8, renameBody, "", 200, `"applied_count":1`)
	b.request(t, 7, "", "", 200, `"is_user":true`)
}

func TestRecordingScope(t *testing.T) {
	b := open(t)
	b.seed(t)
	for _, id := range []string{"c", "d"} {
		b.put(t, "users/"+b.uid+"/conversations/"+id, row{"id": id, "recording_speaker_scopes": []string{"run"}, "recording_speaker_scopes_at_creation": true, "transcript_segments": []row{{"id": id, "speaker_id_scope": "run", "speaker": "SPEAKER_02", "speaker_id": 2}}})
	}
	b.request(t, 7, "", "", 200, `"coverage":"complete"`)
	b.request(t, 8, `{"is_user":true,"voice":{"speaker_id_scope":"run","stream_speaker":"SPEAKER_2"}}`, "", 200, `"applied_count":2`)
}

func TestOwnerAndDeletion(t *testing.T) {
	b := open(t)
	b.seed(t)
	other := b
	other.uid += "other"
	for i, body := range map[int]string{0: rejectBody, 1: "", 3: answerBody, 4: "", 5: "", 7: "", 8: renameBody} {
		other.request(t, i, body, clipQuery, 404, "")
	}
	b.put(t, "account_deletions/"+b.uid, row{"wipe_status": "pending"})
	for i, body := range map[int]string{0: rejectBody, 1: "", 2: "", 4: "", 5: "", 6: `{"save_other_voice_profiles":false}`, 7: "", 8: renameBody} {
		b.request(t, i, body, clipQuery, 409, "account_gate_busy")
	}
	b.request(t, 3, answerBody, "", 503, "account_gate_busy")
	b.request(t, 9, "", "", 403, "journal_unavailable")
	if b.svc.deleted != 0 || b.svc.clips != 0 {
		t.Fatal("escaped fence")
	}
}

func TestLockedAndDeleted(t *testing.T) {
	b := open(t)
	path := "users/" + b.uid + "/conversations/c"
	b.put(t, path, row{"is_locked": true})
	for i, body := range map[int]string{0: rejectBody, 3: answerBody, 4: "", 7: "", 8: renameBody} {
		b.request(t, i, body, clipQuery, 402, "paid plan")
	}
	b.put(t, path, row{"deleted": true})
	b.request(t, 4, "", clipQuery, 404, "Conversation not found")
	b.put(t, path, row{"recording": true})
	b.request(t, 0, rejectBody, clipQuery, 404, "Conversation or speaker not found")
	b.request(t, 4, "", clipQuery, 404, "Conversation not found")
	b.request(t, 8, renameBody, clipQuery, 404, "Conversation not found")
	b.put(t, path, row{"id": "c"})
	b.put(t, "users/"+b.uid+"/deleted_conversations/c", row{"conversation_id": "c"})
	b.request(t, 0, rejectBody, clipQuery, 404, "Conversation or speaker not found")
}

func TestRollback(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.svc.fail = true
	b.request(t, 0, rejectBody, "", 409, "account_gate_busy")
	if b.svc.deleted != 0 || b.read(t, "users/"+b.uid+"/conversations/c")["manual_speaker_assignments"] != nil {
		t.Fatal("leaked failed assignment")
	}
}

func registration() string {
	return `{"version":1,"device":"` + strings.Repeat("a", 64) + `","epoch":"` + strings.Repeat("b", 32) + `"}`
}

func TestJournalRoundTrip(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 9, "", "", 200, `"replay":false`)
	base := strings.TrimSuffix(registration(), "}") + `,"generation":0,`
	end := base + `"operation":"end","end":1}`
	b.request(t, 11, end, "", 409, "held")
	for range 2 {
		b.request(t, 10, registration(), "", 200, `"release":false`)
	}
	offer := base + `"operation":"offer","manifest":"bfe4ae6319f4cedf24fc0bc58a3abfcf63f637fd04ab7b909f165918110ca177","leaves":[{"start":0,"count":1,"sha256":"` + strings.Repeat("c", 64) + `"}]}`
	b.request(t, 11, offer, "", 200, "missing")
	b.request(t, 11, strings.Replace(offer, "bfe4", "cfe4", 1), "", 422, "invalid")
	for range 2 {
		b.request(t, 11, end, "", 200, `"end":1`)
	}
	b.request(t, 11, strings.Replace(end, `"end":1`, `"end":2`, 1), "", 409, "held")
	b.request(t, 10, registration(), "", 403, "journal_unavailable")
	b.put(t, "batch_pipeline_privacy/"+hash([]byte(b.uid)), row{"generation": 1, "blocked": true})
	b.request(t, 11, end, "", 409, "held")
}

func TestJournalLimits(t *testing.T) {
	b := open(t)
	b.seed(t)
	b.request(t, 11, strings.Repeat("x", api.MaxEnvelope+1), "", 413, "too_large")
	if err := b.store.Redis.SetEX(t.Context(), "rl:pendant_journal:v1:"+b.uid, "240", time.Minute); err != nil {
		t.Fatal(err)
	}
	for i, body := range map[int]string{9: "", 10: registration(), 11: "{}"} {
		out := b.request(t, i, body, "", 429, "")
		if out.Header["Retry-After"] == "" {
			t.Fatal("no retry delay")
		}
	}
}
