package pushdrecord

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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

func TestDueBatchRegistrationAndLateFrame(t *testing.T) {
	b, s := recordBench(t)
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
	file := row{"id": "audio", "uid": "owner", "conversation_id": "capture", "chunk_spans": []any{row{"start": int64(10), "end": int64(100)}}}
	write(t, b, conversation, row{"status": "completed", "record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true, "started_at": time.Unix(10, 0), "finished_at": time.Unix(100, 0), "audio_files": []any{file}, closedField: true})
	for range 2 {
		got, e := s.RecoverDue(t.Context(), "owner", "capture", 1, p, false)
		if got != "sealed" || e != nil {
			t.Fatalf("registration %q %v", got, e)
		}
	}
	_, id := recordIdentity("owner", "capture")
	if job := read(t, b, s.jobs()+"/"+id); job["state"] != "record_pending" || job["owner_id"] != "owner" {
		t.Fatal("missing registration")
	}
	s.Config.WorkerSeal = true
	s.Config.RecordingShadow = true
	if _, _, e := s.Begin(t.Context(), "owner", "capture", "late"); e != nil {
		t.Fatal(e)
	}
	if read(t, b, conversation)[closedField] != false {
		t.Fatal("late frame did not reopen")
	}
	seal(t, s, ProducerPending)
	if read(t, b, conversation)[closedField] != false {
		t.Fatal("producer took worker ownership")
	}
}

// The lifecycle contract (backend/tests/support/lifecycle_state_table.py) names RecoverDue as
// the automatic exit for these tokens.
func TestDueTokenExits(t *testing.T) {
	lapsed := row{"pod": "gone", "process_started_at": int64(1), "last_signal_at": int64(100), "lease_expires_at": int64(200)}
	abandoned := row{"pod": "gone", "process_started_at": int64(1), "abandoned_at": int64(100)}
	orphan := row{"pod": "gone", "process_started_at": int64(1)}
	for name, c := range map[string]struct {
		token  row
		pods   []string
		failed bool
		want   string
	}{
		"lease lapsed":             {lapsed, nil, false, "sealed"},
		"abandoned":                {abandoned, nil, false, "sealed"},
		"orphan":                   {orphan, nil, false, "sealed"},
		"lapsed with pod alive":    {lapsed, []string{"gone"}, false, "live"},
		"abandoned with pod alive": {abandoned, []string{"gone"}, false, "live"},
		"upload failed stays held": {orphan, nil, true, "held"},
	} {
		t.Run(name, func(t *testing.T) {
			b, s := recordBench(t)
			write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
			file := row{"id": "audio", "uid": "owner", "conversation_id": "capture", "chunk_spans": []any{row{"start": int64(10), "end": int64(100)}}}
			write(t, b, conversation, row{"status": "in_progress", "record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true, "started_at": time.Unix(10, 0), "finished_at": time.Unix(100, 0), "audio_files": []any{file}, sessionsField: row{"token": c.token}, "record_upload_failed": c.failed})
			p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
			for _, pod := range c.pods {
				p.Present[pod] = true
			}
			got, e := s.RecoverDue(t.Context(), "owner", "capture", 1, p, false)
			if e != nil || got != c.want {
				t.Fatalf("outcome %s want %s err %v", got, c.want, e)
			}
			after := read(t, b, conversation)
			if sealed := after[closedField] == true && !truthy(after[sessionsField]); sealed != (c.want == "sealed") {
				t.Fatalf("custody after %s: %v", got, after)
			}
		})
	}
}

func TestDueStreamSessionAndDeletionSpan(t *testing.T) {
	b, s := recordBench(t)
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
	write(t, b, conversation, row{"status": "in_progress", "record_seal_engine": "go", "started_at": time.Unix(10, 0), "finished_at": time.Unix(100, 0), "external_data": row{"recording_session_id": "session"}, "pod": "gone", "process_started_at": int64(1)})
	const session = "users/owner/recording_sessions/session"
	check := func() {
		t.Helper()
		got, e := s.RecoverDue(t.Context(), "owner", "capture", 0, p, false)
		if e != nil || got != "held" || read(t, b, conversation)["status"] != "in_progress" {
			t.Fatalf("unsafe seal %q %v", got, e)
		}
	}
	write(t, b, session, row{"conversation_id": "capture", "lease_expires_at": time.Unix(11000, 0)})
	check()
	write(t, b, session, row{"conversation_id": "capture", "lease_expires_at": time.Unix(110, 0)})
	write(t, b, "users/owner/deleted_conversations/another", row{"started_at": time.Unix(20, 0), "finished_at": time.Unix(40, 0)})
	check()
}

func TestChaseRetryAfterPark(t *testing.T) {
	now := time.Unix(200000, 0)
	lease := row{"v3_blocked_count": int64(1), "v3_blocked_reason": "target_exists", "v3_blocked_since": now.Add(-time.Hour), "v3_backoff_until": now.Add(-time.Minute)}
	if recoveryBlocked(lease, now) || !recoveryBlocked(lease, time.Time{}) {
		t.Fatal("only existing chases can retry")
	}
	lease["guarded"] = true
	if !recoveryBlocked(lease, now) {
		t.Fatal("guarded")
	}
	delete(lease, "guarded")
	lease["v3_backoff_until"] = now.Add(time.Minute)
	if !recoveryBlocked(lease, now) {
		t.Fatal("unexpired park")
	}
}
