package pushdrecord

import (
	"maps"
	"testing"
	"time"
)

// The row a producer leaves after a clean drain: no token, no pod, not closed.
func TestDueDrainedBatchRecording(t *testing.T) {
	b, s := recordBench(t)
	s.Config.WorkerSeal, s.Config.RecordingShadow = true, true
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	finish := time.Unix(100, 999_600_000)
	span := row{"start": 10.0, "end": 100.999} // stored to the millisecond
	write(t, b, conversation, row{
		"status": "completed", "record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true,
		"started_at": time.Unix(10, 0), "finished_at": finish,
		"audio_files": []any{row{"id": "audio", "uid": "owner", "conversation_id": "capture", "chunk_spans": []any{span}}},
	})
	p := PodProof{s.Clock.Now(), map[string]bool{"worker": true, s.Producer.Pod: true}}
	check := func(want string) {
		t.Helper()
		if got, err := s.RecoverDue(t.Context(), "owner", "capture", 1, p, false); err != nil || got != want {
			t.Fatalf("outcome %q want %q: %v", got, want, err)
		}
	}
	check("live") // No producer ever registered.
	if _, _, err := s.Begin(t.Context(), "owner", "capture", "socket"); err != nil {
		t.Fatal(err)
	}
	check("live") // Its pod still holds the token.
	if err := s.Clear(t.Context(), "owner", "capture", "socket"); err != nil {
		t.Fatal(err)
	}
	seal(t, s, ProducerPending)
	check("sealed")
	if f := read(t, b, conversation); f[closedField] != true || f["status"] != "completed" || f["record_admitted_at"] == nil {
		t.Fatalf("not sealed: %v", f)
	}
}

func TestDueDrainedBatchStillNeedsQuietAndATail(t *testing.T) {
	now := time.Unix(10000, 0)
	p := PodProof{now, map[string]bool{"worker": true}}
	for name, c := range map[string]struct {
		change row
		want   string
	}{
		"drained":          {row{}, "sealed"},
		"live session":     {row{"listen_batch_producer": row{"lease_expires_at": now.Add(time.Minute)}}, "live"},
		"recent audio":     {row{"server_batch_audio_end": float64(now.Unix() - 60)}, "live"},
		"token left":       {row{sessionsField: row{"one": true}}, "live"},
		"another lane":     {row{"record_lane_owner": "batch_sync_v1"}, "live"},
		"short tail":       {row{"finished_at": time.Unix(102, 0)}, "waiting"},
		"no stored audio":  {row{"audio_files": nil}, "missing"},
		"damaged spans":    {row{"audio_files": []any{row{"id": "a", "uid": "u", "conversation_id": "c", "chunk_spans": "z1:broken"}}}, "missing"},
		"packed spans":     {row{"audio_files": []any{row{"id": "a", "uid": "u", "conversation_id": "c", "chunk_timestamps": []any{10.0}, "chunk_spans": packedSpans}}}, "sealed"},
		"failed upload":    {row{"record_upload_failed": true}, "held"},
		"custom providers": {row{"uses_custom_stt": true}, "held"},
	} {
		f := row{"record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "status": "completed", "private_cloud_sync_enabled": true, revisionField: int64(1), closedField: false, sessionsField: row{},
			"started_at": time.Unix(10, 0), "finished_at": time.Unix(100, 0),
			"audio_files": []any{row{"id": "a", "uid": "u", "conversation_id": "c", "chunk_spans": []any{row{"start": 10.0, "end": 100.0}}}}}
		maps.Copy(f, c.change)
		if got := decideDue(f, "u", "c", p, now, 1); got != c.want {
			t.Errorf("%s: got %s want %s", name, got, c.want)
		}
	}
}

// One packed span from 10 to 100 (models/playback_spans.py).
const packedSpans = "z1:eJxzUGEAA4dICA0ACpsA/g=="
