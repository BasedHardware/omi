package main

import (
	"context"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestAudioClaimSkipsOwnersUntilStorageIsBackOn(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i, id := range []string{"refused", "deleting", "purging", "first", "second", "listing"} {
		f.seed(id, id, id, 1)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", now.Add(time.Duration(i-80)*time.Hour), id)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2", now, now.Add(-48*time.Hour))
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE uid='refused'", now)
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE uid='listing'")
	f.exec(`INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging)
		VALUES ('refused',now(),1,'',true,false,false), ('deleting',now(),1,'',true,true,false),
		('purging',now(),1,'',false,false,true), ('listing',now(),1,'',true,false,false)`)
	wantAudioClaim(t, f, now, 2, "first second")
	wantAudioClaim(t, f, now, 8, "")
	var unchanged int
	if err := f.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at=$1", now).Scan(&unchanged); err != nil || unchanged != 4 {
		t.Fatal(unchanged, err)
	}
	f.exec("UPDATE session_owner_privacy SET refused=false WHERE uid='refused'")
	wantAudioClaim(t, f, now.Add(time.Second), 1, "")
	wantAudioClaim(t, f, now.Add(time.Hour), 1, "refused")
}

func TestSwitchedOffPiecesStayOwedUntilItIsOnAgain(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.seed("owner", "bss_deleted", "conv-deleted", 1)
	runtime := &sessionRuntime{store: f.s, gpu: sessionGPU{queue: f.q}}
	var sent []sessionstore.AudioTarget
	runtime.audio = newAudioTasks(prometheus.NewRegistry(), func(_ context.Context, _ docstore.Live, target sessionstore.AudioTarget) error {
		sent = append(sent, target)
		return nil
	})
	f.publish("bss_a", 4)
	f.publish("bss_deleted", 4)
	f.exec("UPDATE sessions SET deleted_at=now(),last_result_at=now()-interval '5 days' WHERE session_id='bss_deleted'")
	f.exec("UPDATE sessions SET last_result_at=now()-interval '25 hours' WHERE session_id='bss_a'")
	tick := func() {
		t.Helper()
		if err := runtime.saveAudio(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	tick()
	if len(sent) != 0 || f.slot() == nil {
		t.Fatalf("switched off: sent = %+v", sent)
	}
	checkGauge(t, runtime.audio.owed, 1)
	var age dto.Metric
	if err := runtime.audio.oldest.Write(&age); err != nil || age.GetGauge().GetValue() < 90000 || age.GetGauge().GetValue() > 90100 {
		t.Fatalf("oldest owed age = %v, %v", age.GetGauge().GetValue(), err)
	}
	runtime.audio.on, f.s.Audio = true, runtime.audio
	tick()
	if len(sent) != 1 || sent[0].ID != "bss_a" || sent[0].Revision != 4 {
		t.Fatalf("switched on: sent = %+v", sent)
	}
	f.settle("saved", true, f.unsaved()...)
	tick()
	checkGauge(t, runtime.audio.owed, 0)
	checkGauge(t, runtime.audio.oldest, 0)
}
