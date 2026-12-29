package pushdrecord

import (
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"testing"
	"time"
)

func TestDueProof(t *testing.T) {
	now := time.Unix(200000, 0)
	proof := PodProof{now, map[string]bool{"worker": true}}
	f := row{"record_seal_engine": "go", "status": "in_progress", "started_at": int64(10), "finished_at": int64(100), "pod": "gone", "process_started_at": int64(1)}
	check := func(want string) {
		t.Helper()
		if got := decideDue(f, "u", "c", proof, now, 0); got != want {
			t.Fatalf("got %s want %s", got, want)
		}
	}
	check("no_audio")
	f["transcript_segments"] = []any{row{"text": "hello"}}
	check("words_saved")
	f["listen_batch_producer"] = row{"lease_expires_at": now.Add(time.Minute)}
	check("live")
	delete(f, "listen_batch_producer")
	proof.Present["gone"] = true
	check("live")
	delete(proof.Present, "gone")
	proof.At = now.Add(-time.Minute)
	check("live")
	proof.At = now
	f["record_lane_owner"] = "batch_live_v1"
	check("missing")
	token := row{"pod": "gone", "process_started_at": int64(12), "last_signal_at": now}
	f[sessionsField] = row{"one": token}
	check("live")
	token["last_signal_at"] = int64(100)
	span := row{"start": int64(10), "end": int64(50)}
	f["audio_files"] = []any{row{"id": "file", "uid": "u", "conversation_id": "c", "chunk_spans": []any{span}}}
	check("partial")
	span["end"] = int64(100)
	check("sealed")
	if !quiet(f, now) || quiet(f, time.Unix(86500, 0)) {
		t.Fatal("quiet threshold")
	}
	if clearSpan(f, []docstore.ScanRow{{Fields: row{"started_at": int64(20), "finished_at": int64(30)}}}) {
		t.Fatal("deleted talk")
	}
}

func TestDueRecoveryTransaction(t *testing.T) {
	b, s := recordBench(t)
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
	check := func(chase bool, want string) {
		t.Helper()
		got, e := s.RecoverDue(t.Context(), "owner", "capture", 0, p, chase)
		if e != nil || got != want {
			t.Fatalf("outcome %s want %s err %v", got, want, e)
		}
	}
	check(false, "missing")
	write(t, b, conversation, row{"status": "in_progress", "record_seal_engine": "go", "pod": "gone", "process_started_at": int64(1), "started_at": int64(10), "finished_at": int64(100), "transcript_segments": []any{row{"text": "hello"}}})
	check(false, "words_saved")
	check(true, "chase")
	for _, k := range []string{"paused", "guarded", "v3_blocked_head", "v3_backoff_until"} {
		write(t, b, "users/owner/conversation_v3_leases/builder", row{k: true})
		check(true, "held")
	}
	const marker = "users/owner/deleted_conversations/capture"
	write(t, b, marker, row{"delete_scope": "not_by_person"})
	check(false, "held")
	write(t, b, marker, row{"delete_scope": "conversation"})
	check(false, "erased")
	if !b.Exists(t, conversation) {
		t.Fatal("direct erase")
	}
}
