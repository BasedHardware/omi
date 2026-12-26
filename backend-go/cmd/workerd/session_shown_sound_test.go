package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const conversationCodecKey = "0123456789abcdef0123456789abcdef"

func openPhoneFixture(t *testing.T) *handoverFixture {
	t.Helper()
	f := newHandoverFixture(t)
	f.gpu.store.KeepStagedAudio, f.gpu.store.HiddenSound = true, &agedCopies{}
	if _, err := f.db.Raw.Doc("users/owner").Set(t.Context(), map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	return f
}

// erase is a person's own delete of a conversation of this phone.
func (f *handoverFixture) erase(from, until int64) {
	f.t.Helper()
	f.eraseOf("owner", from, until)
}

func (f *handoverFixture) eraseOf(uid string, from, until int64) {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("users/"+uid+"/deleted_conversations/gone").Set(f.t.Context(), map[string]any{
		"created_at": time.Unix(from, 0), "started_at": time.Unix(from, 0), "finished_at": time.Unix(until, 0),
		"deleted_at": time.Unix(100000, 0), "client_device_id": "ios_01234567", "client_session_id": nil}); err != nil {
		f.t.Fatal(err)
	}
}

// send uploads ten seconds of the phone and transcribes them: "A100." one second after a start at 100, and
// "B100." eight seconds after it.
func (f *handoverFixture) send(extra string, starts ...float64) {
	f.t.Helper()
	for _, at := range starts {
		f.upload(extra, at)()
	}
}

// upload sends ten seconds of the phone to the GPU. The function it returns brings the words.
func (f *handoverFixture) upload(extra string, at float64) (transcribe func()) {
	f.t.Helper()
	key := session.Key("owner", at, sha256.Sum256([]byte("clip")))
	f.tenant(func(a queue.Admitting) error {
		_, _, err := f.gpu.store.Admit(f.t.Context(), a, session.Chunk{UID: "owner", Key: key, CaptureStart: at, CaptureEnd: at + 10,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: handoverURI("owner", key), Generation: 7},
			Metadata: json.RawMessage(`{"engine_epoch":1,"client_device_id":"ios_01234567"` + extra + `}`)})
		return err
	})
	leases, err := f.gpu.store.ClaimGPU(f.t.Context(), 1, 1, 7200, time.Minute, 3)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("GPU claim: %v %v", leases, err)
	}
	return func() {
		f.t.Helper()
		f.tenant(func(a queue.Admitting) error {
			if granted, err := f.gpu.store.Authorize(f.t.Context(), a, key, leases[0].Reservation()); err != nil || !granted {
				f.t.Fatalf("grant: %t %v", granted, err)
			}
			_, err := f.gpu.store.Settle(f.t.Context(), a, key, leases[0].Reservation(), session.Result{SpeechSeconds: 2, Paid: true,
				Payload: json.RawMessage(fmt.Sprintf(`{"audio_seconds":10,"speech_seconds":2,"language":"en",
					"words":[{"word":"A%[1]v.","speaker":"SPEAKER_00","timestamp":[1,2]},{"word":"B%[1]v.","speaker":"SPEAKER_00","timestamp":[8,9]}],
					"diarization":{"turns":[{"start":1,"end":2,"speaker":"SPEAKER_00"},{"start":8,"end":9,"speaker":"SPEAKER_00"}]},
					"speech_spans":[{"start":1,"end":2},{"start":8,"end":9}]}`, at))})
			return err
		})
	}
}

// publish runs the owner's sessions as the worker does: one round creates, the next one writes, and a refused
// session's successor needs two more.
func (f *handoverFixture) publish() {
	f.t.Helper()
	for range 4 {
		if failed := f.pass(f.writer()); len(failed) > 0 {
			f.t.Fatal(failed)
		}
	}
}

func (f *handoverFixture) writer() batchconv.SessionWriter {
	return batchconv.SessionWriter{Docs: f.db.Store, Codec: crypt.New(conversationCodecKey), Clock: clock.Fixed{T: time.Now()}, Count: func(string, string, int) {}}
}

// pass is one round over the owner's sessions.
func (f *handoverFixture) pass(writer session.ConversationWriter) (failed []error) {
	f.t.Helper()
	var ids []string
	if err := f.pool.QueryRow(f.t.Context(), "SELECT array_agg(session_id ORDER BY session_id) FROM sessions").Scan(&ids); err != nil {
		f.t.Fatal(err)
	}
	for _, id := range ids {
		f.tenant(func(a queue.Admitting) error {
			if err := f.gpu.store.Publish(f.t.Context(), a, id, time.Now().Add(5*time.Minute), writer); err != nil {
				failed = append(failed, err)
			}
			return nil
		})
	}
	return failed
}

// segments is the transcript of a stored conversation.
func (f *handoverFixture) segments(fields map[string]any) json.RawMessage {
	f.t.Helper()
	raw, err := json.Marshal(map[string]any{"base64": fields["transcript_segments"]})
	if err != nil {
		f.t.Fatal(err)
	}
	segments, err := crypt.New(conversationCodecKey).Decode("owner", crypt.Transcript{Segments: raw, Compressed: true})
	if err != nil {
		f.t.Fatal(err)
	}
	if raw, err = json.Marshal(segments); err != nil {
		f.t.Fatal(err)
	}
	return raw
}

// texts returns the words of each of the owner's conversations.
func (f *handoverFixture) texts() []string {
	f.t.Helper()
	docs, err := f.db.Raw.Collection("users/owner/conversations").Documents(f.t.Context()).GetAll()
	if err != nil {
		f.t.Fatal(err)
	}
	texts := []string{}
	for _, doc := range docs {
		if doc.Data()["transcript_segments"] == nil {
			continue
		}
		var lines []struct {
			Text string `json:"text"`
		}
		if json.Unmarshal(f.segments(doc.Data()), &lines) != nil {
			f.t.Fatal("odd transcript")
		}
		words := make([]string, len(lines))
		for i, line := range lines {
			words[i] = line.Text
		}
		texts = append(texts, strings.Join(words, " "))
	}
	slices.Sort(texts)
	return texts
}

func (f *handoverFixture) wantTexts(want ...string) {
	f.t.Helper()
	if got := f.texts(); !slices.Equal(got, want) {
		f.t.Fatalf("conversations %q, want %q", got, want)
	}
}

// edit is a change that the person makes to their one conversation.
func (f *handoverFixture) edit(field string, to any) {
	f.t.Helper()
	docs, err := f.db.Raw.Collection("users/owner/conversations").Documents(f.t.Context()).GetAll()
	if err != nil || len(docs) != 1 {
		f.t.Fatalf("%d conversations: %v", len(docs), err)
	}
	fields := docs[0].Data()
	fields[field] = to
	if _, err := docs[0].Ref.Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// unsaved returns the pieces whose sound the saver is asked for.
func (f *handoverFixture) unsaved() (chunks []session.Chunk) {
	f.t.Helper()
	var ids []string
	if err := f.pool.QueryRow(f.t.Context(), "SELECT array_agg(session_id ORDER BY session_id) FROM sessions WHERE flushed>0").Scan(&ids); err != nil {
		f.t.Fatal(err)
	}
	for _, id := range ids {
		f.tenant(func(a queue.Admitting) error {
			_, found, err := f.gpu.store.UnsavedAudio(f.t.Context(), a, id, "", 100)
			chunks = append(chunks, found...)
			return err
		})
	}
	return chunks
}

// A conversation that is shown and still exists loses nothing when its owner deletes another one of the same
// phone and then more of its own sound arrives.
func TestAPublishedConversationKeepsItsWords(t *testing.T) {
	for name, until := range map[string]int64{"the other one ended just before it": 98, "overlapped it": 105, "covered its first piece": 118} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.send("", 100)
			f.publish()
			f.wantTexts("A100. B100.")
			f.erase(60, until)
			if chunks := f.unsaved(); len(chunks) != 1 || batchconv.DeletedSound(chunks[0]) != nil {
				t.Fatalf("the saver leaves out sound of words that are shown: %v", batchconv.DeletedSound(chunks[0]))
			}
			f.send("", 124)
			f.publish()
			f.wantTexts("A100. B100. A124. B124.")
		})
	}
}

// The same phone and Omi can be used with two accounts. What one of them deletes hides nothing of the other.
func TestADeletionOfAnotherAccountHidesNothing(t *testing.T) {
	f := openPhoneFixture(t)
	f.eraseOf("another", 90, 130)
	f.send("", 100)
	f.publish()
	f.wantTexts("A100. B100.")
	if f.hidden() != 0 {
		t.Fatal("sound of one account waits for a deletion of another")
	}
}

// What was left out of a conversation stays out when more of its sound arrives, also after the mark is gone.
func TestWordsLeftOutOnceStayOut(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(60, 99)
	f.send("", 100)
	f.publish()
	f.wantTexts("B100.")
	if chunks := f.unsaved(); len(chunks) != 1 || !slices.Equal(batchconv.DeletedSound(chunks[0]), [][2]float64{{0, 8}}) {
		t.Fatalf("sound left out: %v", batchconv.DeletedSound(chunks[0]))
	}
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/gone").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.send("", 124)
	f.publish()
	f.wantTexts("B100. A124. B124.")
	if got := f.show(90, 111); got != 0 {
		t.Fatalf("shown %v without the mark", got)
	}
	f.erase(60, 99)
	f.allow()
	if got := f.show(90, 111); got != 1 {
		t.Fatalf("shown %v", got)
	}
	f.publish()
	f.wantTexts("A100.", "B100. A124. B124.")
	left := map[float64]int{}
	for _, c := range f.unsaved() {
		for _, span := range batchconv.DeletedSound(c) {
			left[span[0]]++
		}
	}
	if !maps.Equal(left, map[float64]int{0: 1, 2: 1}) { // Each of the two conversations has only its own sound.
		t.Fatalf("the saver leaves out sound from %v", left)
	}
}

// Shown sound of several files is one ordinary conversation: its playable audio is saved, a held recording's
// receipt sees it, and neither a repeat nor the next file makes its words appear twice.
func TestShownSoundOfSeveralFilesIsOneConversation(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 170)
	f.send(`,"hold_content":"held"`, 100, 112, 124)
	f.publish()
	f.wantTexts()
	f.allow()
	if got := f.show(90, 170); got != 1 {
		t.Fatalf("shown %v", got)
	}
	f.publish()
	shown := "A100. B100. A112. B112. A124. B124."
	f.wantTexts(shown)
	if chunks := f.unsaved(); len(chunks) != 3 {
		t.Fatalf("the saver is asked for %d pieces of 3", len(chunks))
	}
	if waiting := f.one("SELECT count(*) FROM session_chunks c JOIN sessions s USING (uid,session_id) WHERE result IS NOT NULL AND s.flushed<COALESCE(c.backfill_revision,s.revision)"); waiting != 0 {
		t.Fatalf("%v held pieces never count as shown", waiting)
	}
	f.edit("user_title", "Mine")
	if got := f.show(90, 170); got != 0 {
		t.Fatalf("a repeat showed %v", got)
	}
	f.publish()
	f.wantTexts(shown)
	f.send("", 148)
	f.publish()
	f.wantTexts(shown, "A148. B148.")
}

// A conversation that its owner shared or edited gains no words, and hidden ones are no exception. They are shown
// apart, also those of a piece that the phone sent again and that was meant for this conversation only.
func TestShownSoundStaysOutOfASharedConversation(t *testing.T) {
	for _, tc := range []struct {
		field, mark string
		to          any
	}{{"visibility", `{}`, "shared"}, {"user_title", `{}`, "Mine"}, {"visibility", `{"phone_retry":true}`, "shared"}} {
		t.Run(tc.field+tc.mark, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 111)
			f.send("", 100, 148)
			f.exec("UPDATE session_chunks SET metadata=metadata||'" + tc.mark + "'::jsonb WHERE capture_start_s=100")
			f.publish()
			f.wantTexts("A148. B148.")
			f.edit(tc.field, tc.to)
			f.allow()
			f.show(90, 111)
			f.publish()
			f.wantTexts("A100. B100.", "A148. B148.")
		})
	}
}

// The phone sent the piece again after the conversation was shared, which takes no more words. While the phone hears
// "failed" it keeps its file. It hears "completed" once every word is hidden or shown, and not before.
func TestRetryThatIsHiddenAndRefusedIsNotLost(t *testing.T) {
	for name, tc := range map[string]struct {
		until         int64
		shown, answer string
	}{"partly deleted": {126, "A124.", "failed"}, "wholly deleted": {140, "A124. B124.", "completed"}} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.send("", 148)
			f.publish()
			f.edit("visibility", "shared")
			f.erase(110, tc.until)
			f.send(`,"phone_retry":true`, 124)
			f.publish()
			f.wantTexts("A148. B148.")
			if f.hidden() != 1 {
				t.Fatalf("%v hidden", f.hidden())
			}
			f.wantAnswer(tc.answer)
			f.allow()
			if got := f.show(110, 145); got != 1 {
				t.Fatalf("shown %v", got)
			}
			f.publish()
			f.wantTexts(tc.shown, "A148. B148.")
			f.wantAnswer(tc.answer)
		})
	}
}

// wantAnswer checks what the phone hears about the piece that starts at 124.
func (f *handoverFixture) wantAnswer(want string) {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET upload_ids=ARRAY['handle'] WHERE capture_start_s=124 AND NOT metadata ? 'returned'")
	f.tenant(func(a queue.Admitting) error {
		answer, err := f.gpu.store.Status(f.t.Context(), a, "handle")
		if err == nil && answer.Status != want {
			f.t.Fatalf("answered %+v", answer)
		}
		return err
	})
}

// The command runs while a publication that read the mark before is still hiding the words.
func TestShowWaitsForThePublicationThatHides(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.pass(f.writer())
	shown := make(chan int, 1)
	f.bucket().during = func() {
		go func() {
			n, err := f.gpu.store.ShowHidden(t.Context(), "owner", 90, 131, f.writer())
			if err != nil {
				t.Error(err)
			}
			shown <- n
		}()
		for f.one("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'") == 0 {
			select {
			case n := <-shown:
				t.Fatalf("%d sessions shown before the words were hidden", n)
			case <-time.After(10 * time.Millisecond):
			}
		}
	}
	if failed := f.pass(f.writer()); len(failed) > 0 {
		t.Fatal(failed)
	}
	if n := <-shown; n != 1 || f.hidden() != 0 {
		t.Fatalf("%d sessions shown, %v pieces hidden", n, f.hidden())
	}
	f.allow()
	f.publish()
	f.wantTexts("A100. B100.")
	var id string
	if err := f.pool.QueryRow(t.Context(), "SELECT conversation_id FROM sessions WHERE conversation_id IS NOT NULL").Scan(&id); err != nil {
		t.Fatal(err)
	}
	states := make(map[sessionstore.PieceState]int)
	f.tenant(func(a queue.Admitting) error {
		found, _, err := f.gpu.store.Pieces(t.Context(), a, sessionstore.PieceWindow{Conversation: id, Source: "omi", Device: "ios_01234567", Start: 90, End: 131}, 10,
			func(session.Chunk) bool { return true })
		for _, piece := range found {
			states[piece.State]++
		}
		return err
	})
	if states[sessionstore.PieceText] != 1 || states[sessionstore.PieceSilence]+states[sessionstore.PieceNoWords] != 0 {
		t.Fatalf("pieces %v", states)
	}
}

// A publication wrote its conversation without the hidden words, and its own commit was lost. The command comes
// before the next try, which must write what the first one left out.
func TestShowAfterALostPublication(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 100)
	f.send("", 100)
	writer := lossyFlush{f.writer(), new(bool)}
	for !*writer.lost {
		f.pass(writer)
	}
	f.wantTexts("B100.")
	if f.hidden() != 0 {
		t.Fatal("the lost commit hid the words")
	}
	f.allow()
	if got := f.show(80, 150); got != 0 {
		t.Fatalf("shown %v", got)
	}
	f.publish()
	f.wantTexts("A100. B100.")
}
