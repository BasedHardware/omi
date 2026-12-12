package session

import (
	"testing"
	"time"
)

func TestPendingTranscriptKeepsOnlyAPastStamp(t *testing.T) {
	past := FinishStamp{At: finishNow.Add(-time.Minute)}
	if got := PendingTranscript(&past, finishNow); got.State != TranscriptPending || !got.IntentAt.Equal(past.At) {
		t.Fatal(got)
	}
	exact := FinishStamp{At: finishNow}
	if got := PendingTranscript(&exact, finishNow); got.State != TranscriptPending {
		t.Fatal("a stamp at the write clock counts")
	}
	future := FinishStamp{At: finishNow.Add(time.Second)}
	for _, stamp := range []*FinishStamp{nil, {}, &future} {
		if got := PendingTranscript(stamp, finishNow); got.State != TranscriptPendingMissingStamp || !got.IntentAt.IsZero() {
			t.Errorf("%+v: %+v", stamp, got)
		}
	}
}

func TestTranscriptIdentityNamesTheCurrentFinalization(t *testing.T) {
	row := completedRecording()
	if got, ok := TranscriptIdentity(row); !ok || got != (FinishIdentity{JobID: finishJob, Revision: 3}) {
		t.Fatal(got, ok)
	}
	for name, change := range map[string]func(*RecordRow){
		"no intent":        func(r *RecordRow) { r.Intent = nil },
		"empty job":        func(r *RecordRow) { r.Intent.JobID, r.FinalizationJobID = "", "" },
		"nested job":       func(r *RecordRow) { r.Intent.JobID, r.FinalizationJobID = "a/b", "a/b" },
		"other job":        func(r *RecordRow) { r.FinalizationJobID = "other" },
		"boolean revision": func(r *RecordRow) { r.Intent.Revision = IntOf(true) },
		"zero revision":    func(r *RecordRow) { r.Intent.Revision, r.FinalizationRevision = IntValue(0), IntValue(0) },
		"other revision":   func(r *RecordRow) { r.FinalizationRevision = IntValue(4) },
		"finish moved":     func(r *RecordRow) { r.FinishedAt = finishNow.Add(time.Second) },
	} {
		changed := completedRecording()
		change(&changed)
		if _, ok := TranscriptIdentity(changed); ok {
			t.Errorf("%s: identified", name)
		}
	}
	unfinished := completedRecording()
	unfinished.FinishedAt, unfinished.Intent.FinishedAt = time.Time{}, time.Time{}
	if _, ok := TranscriptIdentity(unfinished); !ok {
		t.Error("an absent finish time on both sides is equal, as in Python")
	}
}

func TestMatchesSealRequiresOneClosedUpload(t *testing.T) {
	row := completedRecording()
	jobs := []FinishUnit{{InputRevision: IntValue(7), SealedAt: seal()}, {InputRevision: IntValue(7), SealedAt: seal()}}
	if !MatchesSeal(row, jobs) || !MatchesSeal(row, nil) {
		t.Fatal("a closed row and matching units must match")
	}
	for name, change := range map[string]func(*RecordRow){
		"no revision": func(r *RecordRow) { r.UploadRevision = Int{} },
		"bool rev":    func(r *RecordRow) { r.UploadRevision = IntOf(true) },
		"no seal":     func(r *RecordRow) { r.SealedAt = 0 },
		"other lane":  func(r *RecordRow) { r.LaneOwner = "other" },
		"open":        func(r *RecordRow) { r.AudioClosed = false },
		"deleted":     func(r *RecordRow) { r.Deleted = true },
		"partial":     func(r *RecordRow) { r.AudioPartial = true },
		"failed":      func(r *RecordRow) { r.UploadFailed = true },
		"sessions":    func(r *RecordRow) { r.UploadSessions = true },
		"merged":      func(r *RecordRow) { r.MergedInto = "other" },
	} {
		changed := completedRecording()
		change(&changed)
		if MatchesSeal(changed, jobs) {
			t.Errorf("%s: matched", name)
		}
	}
	if MatchesSeal(row, append(jobs, FinishUnit{InputRevision: IntValue(6), SealedAt: seal()})) ||
		MatchesSeal(row, append(jobs, FinishUnit{InputRevision: IntValue(7), SealedAt: seal() + 1})) {
		t.Error("a unit from another seal matched")
	}
}

func TestLane(t *testing.T) {
	for want, job := range map[string]FinishUnit{
		"gpu":         {},
		"soniox":      {ProviderSettled: true, ProviderService: "soniox"},
		"unsupported": {ProviderSettled: true, ProviderService: "soniox", LastAttemptOutcome: "error"},
	} {
		if got := Lane(job); got != want {
			t.Errorf("want %s, got %s", want, got)
		}
	}
	cases := []struct {
		job  FinishUnit
		want string
	}{
		{FinishUnit{STTRoute: "parakeet"}, "gpu"},
		{FinishUnit{STTRoute: "provider"}, "unsupported"},
		{FinishUnit{ProviderSettled: true, ProviderService: "soniox", LastAttemptOutcome: "ok"}, "soniox"},
		{FinishUnit{ProviderSettled: true, ProviderService: "modulate"}, "unsupported"},
		{FinishUnit{ProviderSettled: true, ProviderFailed: true}, "gpu"},
		{FinishUnit{ProviderService: "soniox", STTRoute: "provider"}, "unsupported"},
	}
	for _, c := range cases {
		if got := Lane(c.job); got != c.want {
			t.Errorf("%+v: want %s, got %s", c.job, c.want, got)
		}
	}
}

func TestRecordAndOwnerIdentityMatchPython(t *testing.T) {
	// hashlib.sha256(b'record-v1:owner:capture'), then of f'{content}:0', and owner_key('owner').
	content, first := RecordIdentity(finishOwner, finishCID)
	if content != "b2a85152a2f05c9b1b82aaf7a54d21697eade20de697e339f49cf0b5c899f187" ||
		first != "61723c806a9d22b785556b28c9bbabb27b2e0619d4a074e3193d6014abe0bc8b" {
		t.Fatal(content, first)
	}
	if OwnerKey(finishOwner) != "4c1029697ee358715d3a14a2add817c4b01651440de808371f78165ac90dc581" {
		t.Fatal(OwnerKey(finishOwner))
	}
}

func transcriptFixture() (RecordBinding, RecordRow, []FinishUnit) {
	content, _ := RecordIdentity(finishOwner, finishCID)
	binding := RecordBinding{OwnerID: finishOwner, TargetConversationID: finishCID, ContentID: content, JobID: "bp_" + content}
	identity := &FinishIdentity{JobID: finishJob, Revision: 3}
	row := completedRecording()
	row.FinishStamp = &FinishStamp{At: finishNow.Add(-time.Minute)}
	jobs := []FinishUnit{
		{Identity: identity, Priority: IntValue(0)},
		{Identity: identity, Priority: IntValue(2), AdmittedPriority: IntValue(1)},
	}
	return binding, row, jobs
}

func TestTranscriptTargetFencesIdentityAndRecord(t *testing.T) {
	binding, row, jobs := transcriptFixture()
	if got, ok := TranscriptTarget(binding, row, jobs); !ok || got.JobID != finishJob {
		t.Fatal(got, ok)
	}
	if _, ok := TranscriptTarget(binding, row, nil); ok {
		t.Error("no units")
	}
	if _, ok := TranscriptTarget(binding, row, append(jobs, FinishUnit{})); ok {
		t.Error("a unit without the identity")
	}
	if _, ok := TranscriptTarget(binding, row, append(jobs, FinishUnit{Identity: &FinishIdentity{JobID: finishJob, Revision: 2}})); ok {
		t.Error("a unit from an older finalization")
	}
	moved := binding
	moved.TargetConversationID = "other"
	if _, ok := TranscriptTarget(moved, row, jobs); ok {
		t.Error("a binding for another recording")
	}
	moved = binding
	moved.JobID = "bp_other"
	if _, ok := TranscriptTarget(moved, row, jobs); ok {
		t.Error("a binding for another upload job")
	}
	row.Intent = nil
	if _, ok := TranscriptTarget(binding, row, jobs); ok {
		t.Error("a row without an intent")
	}
}

func TestSettleTranscript(t *testing.T) {
	binding, row, jobs := transcriptFixture()
	finish := FinishIdentity{JobID: finishJob, Revision: 3}
	open := TranscriptReceipt{State: TranscriptPending, IntentAt: row.FinishStamp.At}
	job := FinalizationJob{UID: finishOwner, ConversationID: finishCID, Revision: IntValue(3),
		Outcome: "server_batch_capture", Receipt: &open}
	got, ok := SettleTranscript(binding, finish, job, row, jobs, TranscriptLanded)
	if !ok || got.State != TranscriptLanded || got.Lane != "gpu" || got.Priority != "recent" || !got.IntentAt.Equal(open.IntentAt) {
		t.Fatalf("%+v %v", got, ok)
	}
	if latency, ok := TranscriptLatency(got, finishNow); !ok || latency != time.Minute {
		t.Fatal(latency, ok)
	}
	for _, state := range []TranscriptState{TranscriptEmpty, TranscriptTerminalFailure} {
		settled, settledOK := SettleTranscript(binding, finish, job, row, nil, state)
		if !settledOK || settled.State != state || settled.Lane != "" {
			t.Errorf("%s: %+v", state, settled)
		}
		if _, observed := TranscriptLatency(settled, finishNow); observed {
			t.Errorf("%s must not observe latency", state)
		}
	}
	for name, change := range map[string]func(*FinalizationJob){
		"owner":    func(j *FinalizationJob) { j.UID = "other" },
		"target":   func(j *FinalizationJob) { j.ConversationID = "other" },
		"revision": func(j *FinalizationJob) { j.Revision = IntValue(4) },
		"outcome":  func(j *FinalizationJob) { j.Outcome = "client" },
		"absent":   func(j *FinalizationJob) { j.Receipt = nil },
		"settled":  func(j *FinalizationJob) { j.Receipt = &TranscriptReceipt{State: TranscriptLanded} },
	} {
		changed := job
		change(&changed)
		if _, ok := SettleTranscript(binding, finish, changed, row, jobs, TranscriptLanded); ok {
			t.Errorf("%s: settled", name)
		}
	}
	missing := TranscriptReceipt{State: TranscriptPendingMissingStamp}
	unstamped := job
	unstamped.Receipt = &missing
	if res, _ := SettleTranscript(binding, finish, unstamped, row, jobs, TranscriptLanded); res.State != TranscriptMissingStamp {
		t.Error("a receipt opened without a stamp stays without one")
	}
	restamped := row
	restamped.FinishStamp = &FinishStamp{At: finishNow}
	if res, _ := SettleTranscript(binding, finish, job, restamped, jobs, TranscriptLanded); res.State != TranscriptMissingStamp {
		t.Error("a restamped Finish no longer proves the opened intent")
	}
	soniox := FinishUnit{ProviderSettled: true, ProviderService: "soniox", Priority: IntValue(0)}
	if res, _ := SettleTranscript(binding, finish, job, row, []FinishUnit{soniox, soniox}, TranscriptLanded); res.Lane != "soniox" || res.Priority != "fresh" {
		t.Errorf("soniox: %+v", res)
	}
	for name, speech := range map[string][]FinishUnit{
		"none":        nil,
		"mixed":       {jobs[0], soniox},
		"unsupported": {{STTRoute: "provider", Priority: IntValue(0)}},
	} {
		if res, _ := SettleTranscript(binding, finish, job, row, speech, TranscriptLanded); res.State != TranscriptUnsupportedLane {
			t.Errorf("%s: %+v", name, res)
		}
	}
	for name, unit := range map[string]FinishUnit{
		"absent":        {},
		"backlog":       {Priority: IntValue(3)},
		"negative":      {Priority: IntValue(-1)},
		"boolean":       {Priority: IntOf(true)},
		"null admitted": {AdmittedPriority: IntOf(nil), Priority: IntValue(0)},
	} {
		if res, _ := SettleTranscript(binding, finish, job, row, []FinishUnit{jobs[0], unit}, TranscriptLanded); res.State != TranscriptMissingPriority {
			t.Errorf("%s: %+v", name, res)
		}
	}
	if _, ok := TranscriptLatency(got, finishNow.Add(-2*time.Minute)); ok {
		t.Error("a commit before the intent must not observe")
	}
}
