package main

import (
	"context"
	"encoding/base64"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// cut says that the owner deleted a part of what these conversations recorded.
func (f sessionAudioFixture) cut(uid string, conversations ...string) {
	f.t.Helper()
	body := `{"conversations":["` + strings.Join(conversations, `","`) + `"]}`
	if code, raw := f.raw(uid, sessionAudioCutPath, body); code != http.StatusOK {
		f.t.Fatalf("cut %v = %d %s", conversations, code, raw)
	}
}

// due lists the sessions that owe a save at this time.
func (f sessionAudioFixture) due(at time.Time) (ids []string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT COALESCE(array_agg(uid||'/'||session_id ORDER BY uid,session_id),'{}') FROM sessions WHERE audio_retry_at=$1", at).Scan(&ids); err != nil {
		f.t.Fatal(err)
	}
	return ids
}

func TestADeletedPartMakesItsSavedSessionOweASave(t *testing.T) {
	f := newSessionAudioFixture(t)
	for _, name := range []string{"a", "b", "c", "d", "e"} {
		f.seed("owner", "bss_"+name, "conv-"+name, 2)
	}
	f.seed("other", "bss_other", "conv-a", 1)
	f.seed("wiped", "bss_wiped", "conv-a", 1)
	settled := func(state string, sessions ...string) {
		f.exec("UPDATE session_chunks SET audio_state=$1 WHERE session_id=ANY($2)", state, sessions)
	}
	settled("saved", "bss_a", "bss_d", "bss_e", "bss_other", "bss_wiped")
	settled("staged_missing", "bss_b") // A save that died can have stored it. Nothing was saved of bss_c.
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_d'")
	if err := f.q.EraseQueue(t.Context(), "wiped"); err != nil {
		t.Fatal(err)
	}
	sent := f.offers()
	want := []string{"owner/bss_a", "owner/bss_b"}
	for range 2 {
		f.cut("owner", "conv-a", "conv-b", "conv-c", "conv-d", "unknown")
		f.cut("wiped", "conv-a")
		if got := f.due(f.now); !slices.Equal(got, want) || len(*sent) != 0 {
			t.Fatalf("due = %v, want %v, asked for %v", got, want, *sent)
		}
	}
	var others int
	if err := f.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at IS NOT NULL").Scan(&others); err != nil || others != len(want) {
		t.Fatalf("%d sessions owe a save, want %d: %v", others, len(want), err)
	}
}

func TestADeletedPartNeverPostponesASave(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.settle("saved", false, f.unsaved()...)
	earlier := f.now.Add(-time.Hour)
	for from, want := range map[time.Time]time.Time{earlier: earlier, f.now.Add(sessionstore.AudioRetry): f.now} {
		f.exec("UPDATE sessions SET audio_retry_at=$1", from)
		f.cut("owner", "conv-a")
		if got := f.slot(); got == nil || !got.Equal(want) {
			t.Fatalf("due %v became %v, want %v", from, got, want)
		}
	}
}

// The save that is out can have looked at the deletions before this one.
func TestASaveDoesNotSettleADeletionThatCameDuringIt(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	keys := f.unsaved()
	lease := f.now.Add(sessionstore.AudioRetry)
	f.exec("UPDATE sessions SET audio_retry_at=$1", lease)
	f.settle("saved", false, keys...)
	f.cut("owner", "conv-a")
	f.settle("", true)
	if got := f.slot(); got == nil || !got.Equal(f.now) {
		t.Fatalf("the save settled the deletion: due %v", got)
	}
	ahead := f.now.Add(20 * time.Second) // Another process's clock, or a settle that waited for its lock.
	f.exec("UPDATE sessions SET audio_retry_at=$1", ahead)
	f.settle("", true)
	if got := f.slot(); got == nil || !got.Equal(ahead) {
		t.Fatalf("the save settled the deletion: due %v", got)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1", lease) // The next save has it.
	f.settle("", true)
	if got := f.slot(); got != nil {
		t.Fatalf("the save after the deletion left the session owed: due %v", got)
	}
}

// Switched off, nobody saves because of a deletion. The session stays owed, and the general save finds it once it is on.
func TestADeletedPartIsSavedOnlyByTheGeneralSave(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.settle("saved", false, f.unsaved()...)
	f.exec("UPDATE sessions SET audio_retry_at=NULL")
	runtime := &sessionRuntime{store: f.s, gpu: sessionGPU{queue: f.q}, audio: newAudioTasks(prometheus.NewRegistry(), nil)}
	var sent []string
	runtime.audio.send = func(_ context.Context, _ docstore.Live, target sessionstore.AudioTarget) error {
		sent = append(sent, target.ID)
		return nil
	}
	f.cut("owner", "conv-a")
	for _, on := range []bool{false, true, true} {
		runtime.audio.on = on
		if err := runtime.saveAudio(t.Context()); err != nil {
			t.Fatal(err)
		}
		if !on && (len(sent) != 0 || !f.slot().Equal(f.now)) {
			t.Fatalf("switched off: asked for %v, due %v", sent, f.slot())
		}
	}
	if !slices.Equal(sent, []string{"bss_a"}) {
		t.Fatalf("asked for %v", sent)
	}
}

func TestADeletedPartIsClaimedByTheListedSaver(t *testing.T) {
	s := newListedSaver(t)
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other-owner")))
	s.seed("owner", "bss_a", "conv-a", 1)
	s.settle("saved", false, s.unsaved()...)
	s.exec("UPDATE sessions SET audio_retry_at=NULL")
	body := `{"conversations":["conv-a"]}`
	if code, _ := s.raw("owner", sessionAudioCutPath, body); code != http.StatusUnauthorized || s.slot() != nil {
		t.Fatalf("the saver marked a session itself: %d", code)
	}
	edge := base64.RawURLEncoding.EncodeToString([]byte("owner")) + ":" + strconv.FormatInt(s.now.Unix()+30, 10)
	if w := audioRequest(s.mux, []byte(strings.Repeat("e", 32)), "POST", sessionAudioCutPath, edge, body); w.Code != http.StatusOK {
		t.Fatal(w.Code)
	}
	for _, want := range [][]string{{"bss_a"}, nil} {
		if got := s.claim(8, http.StatusOK); !slices.Equal(got, want) {
			t.Fatalf("claimed %v, want %v", got, want)
		}
	}
}

func TestACutRequestIsAnsweredOnlyOnceItIsStored(t *testing.T) {
	f := newSessionAudioFixture(t)
	for _, body := range []string{`{}`, `{"conversations":[]}`, `{"conversations":["a/b"]}`, `{"conversations":["a",""]}`, `{"conversations":["a"],"uid":"other"}`} {
		if code, _ := f.raw("owner", sessionAudioCutPath, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("%s = %d", body, code)
		}
	}
	var ended queue.Admitting
	if err := f.q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		ended = sc.Admitting()
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if err := f.s.OweCutAudio(t.Context(), ended, []string{"conv-a"}, f.now); err == nil {
		t.Fatal("marked without the owner's erasure barrier")
	}
	f.pool.Close()
	if code, _ := f.raw("owner", sessionAudioCutPath, `{"conversations":["conv-a"]}`); code != http.StatusServiceUnavailable {
		t.Fatalf("a mark that was not stored = %d", code)
	}
}
