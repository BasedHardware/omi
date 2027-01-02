package pushdrecord

import (
	"maps"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// A batch recording whose producer drained without sending a frame (record_upload_revision set,
// record_upload_sessions empty) — the exact shape a creation-marked Go recording leaves behind.
func emptyBatch(change row) row {
	f := row{
		"status": "in_progress", "record_seal_engine": "go", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true,
		"server_batch_audio_received": false, "has_content": false, revisionField: int64(1), closedField: false, sessionsField: row{},
		"started_at": time.Unix(10, 0), "finished_at": time.Unix(100, 0),
	}
	maps.Copy(f, change)
	return f
}

func TestDueBatchWithoutAudioIsFinal(t *testing.T) {
	codec := crypt.New("fixture-secret-of-at-least-32-bytes")
	stored := func(raw string, enhanced bool) any {
		t.Helper()
		value, err := codec.ProtectJSON("owner", []byte(raw), enhanced)
		if err != nil {
			t.Fatal(err)
		}
		return value
	}
	words := `[{"text":"hello"}]`
	for name, c := range map[string]struct {
		change row
		bytes  int64
		want   string
	}{
		"never sent a frame":      {nil, 0, "no_audio"},
		"never registered upload": {row{revisionField: nil, "pod": "gone", "process_started_at": int64(1)}, 0, "no_audio"},
		"completed by producer":   {row{"status": "completed"}, 0, "no_audio"},
		"empty list":              {row{"transcript_segments": []any{}}, 0, "no_audio"},
		"stored empty":            {row{"transcript_segments": stored("[]", false), "transcript_segments_compressed": true}, 0, "no_audio"},
		"encrypted empty":         {row{"transcript_segments": stored("[]", true), "transcript_segments_compressed": true}, 0, "no_audio"},
		"stored words":            {row{"transcript_segments": stored(words, false), "transcript_segments_compressed": true}, 0, "missing"},
		"encrypted words":         {row{"transcript_segments": stored(words, true), "transcript_segments_compressed": true}, 0, "missing"},
		"unreadable words":        {row{"transcript_segments": "damaged", "transcript_segments_compressed": true}, 0, "missing"},
		"offloaded words":         {row{"transcript_segments": row{"format": "parts"}}, 0, "missing"},
		"words":                   {row{"transcript_segments": []any{row{"text": "hello"}}}, 0, "missing"},
		"words in parts":          {row{"transcript_parts_present": true}, 0, "missing"},
		"observed bytes":          {nil, 1, "missing"},
		"manifest":                {row{"audio_files": []any{row{"id": "audio"}}}, 0, "missing"},
		"abandoned upload":        {row{sessionsField: row{"one": row{"pod": "gone", "process_started_at": int64(12)}}}, 0, "missing"},
		"first frame":             {row{"server_batch_audio_received": true}, 0, "missing"},
		"archive bounds":          {row{"server_batch_audio_end": int64(100)}, 0, "missing"},
		"document bytes":          {row{"audio_bytes": int64(1)}, 0, "missing"},
		"phone copy":              {row{"record_wal_handoff_present": true}, 0, "missing"},
		"Go upload":               {row{"sync_batch_session_id": "session"}, 0, "missing"},
		"other content":           {row{"status": "completed", "has_content": true}, 0, "missing"},
	} {
		t.Run(name, func(t *testing.T) {
			b, s := recordBench(t)
			s.Config.Codec = codec
			write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
			before := emptyBatch(c.change)
			write(t, b, conversation, before)
			p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
			for range 2 { // A worker that stopped before it saved the outcome gets it again.
				got, err := s.RecoverDueDetail(t.Context(), "owner", "capture", c.bytes, p, false)
				if err != nil || got != (DueOutcome{Outcome: c.want}) {
					t.Fatalf("outcome %+v want %s: %v", got, c.want, err)
				}
				f := read(t, b, conversation)
				sealed := f["status"] == "completed" && f["has_content"] == false && f["record_transcription_empty"] == true &&
					f[closedField] == true && f["go_record_chase"] == true
				if sealed != (c.want == "no_audio") {
					t.Fatalf("after %s: %v", c.want, f)
				}
				if c.want == "missing" && (f["status"] != before["status"] || f[closedField] != false) {
					t.Fatalf("changed a recording that had evidence: %v", f)
				}
			}
			if _, id := recordIdentity("owner", "capture"); b.Exists(t, s.jobs()+"/"+id) {
				t.Fatal("registered a job without audio")
			}
		})
	}
}

func TestDueBlockedAccountHoldsThenSeals(t *testing.T) {
	const hold, lease, privacy = "legal_holds/owner", "users/owner/conversation_v3_leases/builder", "batch_pipeline_privacy/"
	allowed := row{"private_cloud_sync_enabled": true}
	for name, c := range map[string]struct {
		path           string
		block, unblock row
	}{
		"legal hold":       {hold, row{"active": true}, row{"active": false}},
		"cloud sync off":   {"users/owner", row{"private_cloud_sync_enabled": false}, allowed},
		"migration":        {"users/owner", row{"private_cloud_sync_enabled": true, "migration_status": "running"}, allowed},
		"protection level": {"users/owner", row{"private_cloud_sync_enabled": true, "data_protection_level": "private"}, allowed},
		"privacy block":    {privacy + digest("owner"), row{"blocked": true}, row{"blocked": false}},
		"builder paused":   {lease, row{"paused": true}, row{"paused": false}},
		"builder guarded":  {lease, row{"guarded": true}, row{"guarded": false}},
		"builder blocked":  {lease, row{"v3_blocked_head": "card"}, row{}},
	} {
		t.Run(name, func(t *testing.T) {
			b, s := recordBench(t)
			write(t, b, "users/owner", allowed)
			file := row{"id": "audio", "uid": "owner", "conversation_id": "capture", "chunk_spans": []any{row{"start": int64(10), "end": int64(100)}}}
			write(t, b, conversation, emptyBatch(row{"has_content": true, "server_batch_audio_received": true, "audio_files": []any{file}}))
			write(t, b, c.path, c.block)
			p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
			check := func(want string) {
				t.Helper()
				got, err := s.RecoverDueDetail(t.Context(), "owner", "capture", 1, p, false)
				if err != nil || got != (DueOutcome{Outcome: want}) {
					t.Fatalf("outcome %+v want %s: %v", got, want, err)
				}
				if f := read(t, b, conversation); (f[closedField] == true) != (want == "sealed") {
					t.Fatalf("closed %v after %s", f[closedField], want)
				}
			}
			check("held")
			write(t, b, c.path, c.unblock)
			check("sealed")
		})
	}
}

// Only the account's own refusal is a hold. A read that fails must stay an error.
func TestDueGuardReportsFailedReads(t *testing.T) {
	b, s := recordBench(t)
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	write(t, b, conversation, emptyBatch(nil))
	s.Docs = b.Refusing(t, codes.PermissionDenied, "batch_pipeline_privacy/"+digest("owner"))
	if _, err := s.RecoverDueDetail(t.Context(), "owner", "capture", 0, PodProof{s.Clock.Now(), map[string]bool{"worker": true}}, false); err == nil {
		t.Fatal("a failed privacy read became a hold")
	}
}

func TestDueReportsWhoOwnsTheSeal(t *testing.T) {
	b, s := recordBench(t)
	write(t, b, "users/owner", row{"private_cloud_sync_enabled": true})
	p := PodProof{s.Clock.Now(), map[string]bool{"worker": true}}
	for _, engine := range []any{nil, "python"} {
		f := emptyBatch(row{"record_seal_engine": engine})
		write(t, b, conversation, f)
		for chase, want := range map[bool]DueOutcome{false: {"held", true}, true: {"held", false}} {
			if got, err := s.RecoverDueDetail(t.Context(), "owner", "capture", 0, p, chase); err != nil || got != want {
				t.Fatalf("engine %v chase %t: %+v want %+v: %v", engine, chase, got, want, err)
			}
		}
		if got, err := s.RecoverDue(t.Context(), "owner", "capture", 0, p, false); err != nil || got != "held" {
			t.Fatalf("label %q: %v", got, err)
		}
	}
}
