package rules

import (
	"encoding/json"
	"os"
	"slices"

	"testing"
	"time"
)

type custodyShape struct {
	Status PhoneStatus  `json:"status"`
	Reason StatusReason `json:"reason_code"`
	PollMS int          `json:"poll_after_ms"`
}

// Recreate the one- and two-unit product in test_batch_pipeline_custody_property.py.
// Compare the exact sets, including whether every sibling has settled.
func TestPhonePollCustodyShapes(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../../backend/tests/fixtures/custody_status_shapes.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Resolved   []custodyShape `json:"resolved"`
		Unresolved []custodyShape `json:"unresolved"`
	}
	if err := json.Unmarshal(data, &fixture); err != nil {
		t.Fatal(err)
	}
	states := []PollSibling{
		{State: Pending}, {State: Pending, Leased: true}, {State: ResultReady},
		{State: Committed}, {State: Committed, Recovery: RecoveryHeld}, {State: Committed, Recovery: "recovered"},
		{State: Held}, {State: Held, Recovery: RecoveryHeld}, {State: Held, Recovery: RecoveryPrepared},
		{State: Held, Recovery: RecoveryRunning}, {State: Held, Recovery: RecoveryFailedHeld},
		{State: Held, Recovery: "recovered"}, {State: Held, Recovery: "cancelled"},
		{State: Held, Recovery: RecoveryFailedHeld, OperatorOpen: true},
	}
	resolved, unresolved := map[custodyShape]bool{}, map[custodyShape]bool{}
	for i, one := range states {
		collectCustodyShapes(t, []PollSibling{one}, resolved, unresolved)
		for _, two := range states[i:] {
			collectCustodyShapes(t, []PollSibling{one, two}, resolved, unresolved)
		}
	}
	for _, shapes := range []struct {
		name string
		want []custodyShape
		got  map[custodyShape]bool
	}{
		{"resolved", fixture.Resolved, resolved},
		{"unresolved", fixture.Unresolved, unresolved},
	} {
		for _, want := range shapes.want {
			key := want
			if !shapes.got[key] {
				t.Errorf("%s shape missing: %+v", shapes.name, key)
			}
			delete(shapes.got, key)
		}
		if len(shapes.got) > 0 {
			t.Errorf("additional %s shapes: %v", shapes.name, shapes.got)
		}
	}
}

func collectCustodyShapes(t *testing.T, units []PollSibling, resolved, unresolved map[custodyShape]bool) {
	t.Helper()
	allTerminal := true
	for _, one := range units {
		allTerminal = allTerminal && one.State == Committed && !one.OperatorOpen &&
			one.Recovery != RecoveryHeld && one.Recovery != RecoveryPrepared &&
			one.Recovery != RecoveryRunning && one.Recovery != RecoveryFailedHeld
	}
	in := phonePollInput(units...)
	total := len(units)
	for _, ledger := range []struct {
		status LedgerStatus
		result *ContentResult
	}{
		{},
		{LedgerPartial, partialContent(total)},
		{LedgerCompleted, &ContentResult{TotalSegments: total, Errors: []string{}, HeldAudio: true}},
		{LedgerCompleted, completedContent(total)},
	} {
		if ledger.status == LedgerCompleted && !ledger.result.HeldAudio && !allTerminal {
			continue
		}
		in.Ledger, in.Result = ledger.status, ledger.result
		for _, enabled := range []bool{true, false} {
			in.HeldTerminalEnabled = enabled
			out := DerivePhonePoll(in)
			key := custodyShape{Status: out.Status, Reason: out.Reason, PollMS: out.PollAfterMS}
			if allTerminal {
				resolved[key] = true
			} else {
				if out.Status == PhoneCompleted {
					t.Fatalf("unresolved siblings %+v acknowledged", units)
				}
				unresolved[key] = true
			}
		}
	}
}

func TestPhonePollPrecedenceAndFields(t *testing.T) {
	t.Parallel()
	stamp := time.Date(2026, 12, 31, 23, 59, 58, 0, time.UTC)
	completed := phonePollInput(PollSibling{State: Committed}, PollSibling{State: Committed})
	completed.Ledger, completed.Result, completed.CompletedAt = LedgerCompleted, completedContent(3), &stamp
	partial := phonePollInput(PollSibling{State: Committed}, PollSibling{State: Committed, Recovery: RecoveryHeld})
	partial.Ledger, partial.Result = LedgerPartial, partialContent(3)
	changed := func(in PhonePollInput, edit func(*PhonePollInput)) PhonePollInput {
		in.Siblings = append([]PollSibling(nil), in.Siblings...)
		edit(&in)
		return in
	}

	checks := []struct {
		name string
		in   PhonePollInput
		want PhonePoll
	}{
		{"wrong owner", changed(completed, func(in *PhonePollInput) { in.OwnerMatches = false }), PhonePoll{Access: PollForbidden}},
		{"unknown job", changed(completed, func(in *PhonePollInput) { in.Found = false }), PhonePoll{Access: PollNotFound}},
		{"privacy snapshot required", changed(completed, func(in *PhonePollInput) { in.Privacy = "" }), PhonePoll{Access: PollPrivacyBlocked}},
		{"wrong generation", changed(completed, func(in *PhonePollInput) { in.GenerationMatches = false }), PhonePoll{Access: PollPrivacyBlocked}},
		{"erased audio denies disclosure", changed(completed, func(in *PhonePollInput) { in.Siblings[0].AudioErased = true }), PhonePoll{Access: PollPrivacyBlocked}},
		{"mixed privacy denial", changed(completed, func(in *PhonePollInput) { in.Privacy = PollOtherPrivacyDenial }), PhonePoll{Access: PollPrivacyBlocked}},
		{"cancelled before privacy checks", changed(completed, func(in *PhonePollInput) { in.Cancelled = true; in.GenerationMatches = false }), PhonePoll{
			Status: PhoneFailed, Reason: ReasonOwnerCancelled, TotalSegments: 2, FailedSegments: 2,
		}},
		{"completed ledger is authoritative", completed, PhonePoll{
			Status: PhoneCompleted, TotalSegments: 3, ProcessedSegments: 2, SuccessfulSegments: 3,
			Result: completed.Result, IncludeCompletedAt: true, CompletedAt: &stamp,
		}},
		{"completed frame experiment can publish an empty verified range list", changed(completed, func(in *PhonePollInput) {
			in.FrameOutcomesEnabled, in.FrameOutcomes = true, []FrameOutcome{}
		}), PhonePoll{
			Status: PhoneCompleted, TotalSegments: 3, ProcessedSegments: 2, SuccessfulSegments: 3,
			Result: &ContentResult{TotalSegments: 3, NewMemories: []string{"conversation"}, UpdatedMemories: []string{}, Outcome: ContentSuccess,
				Errors: []string{}, FrameOutcomes: []FrameOutcome{}}, IncludeCompletedAt: true, CompletedAt: &stamp,
		}},
		{"deleted conversation acknowledges without IDs", changed(completed, func(in *PhonePollInput) { in.Privacy = PollOnlyUserDeletions }), PhonePoll{
			Status: PhoneCompleted, Reason: ReasonConversationDeleted, TotalSegments: 3, ProcessedSegments: 3, SuccessfulSegments: 3,
			Result: &ContentResult{TotalSegments: 3, NewMemories: []string{}, UpdatedMemories: []string{}, Errors: []string{}}, IncludeCompletedAt: true, CompletedAt: &stamp,
		}},
		{"deleted conversation with missing audio", changed(completed, func(in *PhonePollInput) {
			in.Privacy = PollOnlyUserDeletions
			in.Siblings[0].ArtifactMissing = true
		}), PhonePoll{Access: PollPrivacyBlocked}},
		{"unfinished conversation deletion denies disclosure", changed(partial, func(in *PhonePollInput) { in.Privacy = PollOnlyUserDeletions }), PhonePoll{Access: PollPrivacyBlocked}},
		{"partial uses durable result counts", partial, PhonePoll{
			Status: PhoneProcessing, Reason: ReasonUnitHeld, PollAfterMS: 300000, TotalSegments: 3,
			ProcessedSegments: 2, SuccessfulSegments: 2, FailedSegments: 1, Result: partial.Result,
		}},
		{"missing input keeps custody even with completed ledger", changed(completed, func(in *PhonePollInput) {
			in.Siblings[1] = PollSibling{State: Held, ArtifactMissing: true}
		}), PhonePoll{Status: PhoneFailed, Reason: ReasonArtifactMissing, TotalSegments: 2, ProcessedSegments: 1, SuccessfulSegments: 1, FailedSegments: 1}},
		{"expiring input precedes missing and partial", changed(partial, func(in *PhonePollInput) {
			in.Siblings[1] = PollSibling{State: Dead, ArtifactMissing: true, InputExpiring: true}
		}), PhonePoll{Status: PhoneFailed, Reason: ReasonArtifactMissing, TotalSegments: 2, ProcessedSegments: 1, SuccessfulSegments: 1,
			FailedSegments: 1, Result: partial.Result, Errors: []string{workerQuarantined}}},
	}
	for _, tt := range checks {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			checkPhonePoll(t, tt.in, tt.want)
		})
	}
}

func TestPhonePollAllowanceAndOperatorWait(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 31, 23, 59, 58, 700000000, time.UTC)
	retry := int64(2)
	// The Go snapshot uses Pending for allowance_held, distinct from worker quarantine.
	allowance := PollSibling{State: Pending, AllowanceHeld: true}
	for _, tt := range []struct {
		name     string
		siblings []PollSibling
		want     PhonePoll
	}{
		{"queued allowance until UTC reset", []PollSibling{allowance}, PhonePoll{Status: PhoneQueued, Reason: ReasonAllowanceHeld, PollAfterMS: 300000, RetryAfter: &retry, TotalSegments: 1, IncludeCompletedAt: true}},
		{"partial progress still waits on allowance", []PollSibling{{State: Committed}, allowance}, PhonePoll{Status: PhoneProcessing, Reason: ReasonAllowanceHeld, PollAfterMS: 300000, RetryAfter: &retry, ProcessedSegments: 1, TotalSegments: 2, IncludeCompletedAt: true}},
		{"one ordinary pending unit removes allowance reason", []PollSibling{{State: Pending}, allowance}, PhonePoll{Status: PhoneQueued, PollAfterMS: 3000, TotalSegments: 2, IncludeCompletedAt: true}},
		{"operator intent keeps fast polling and hides IDs", []PollSibling{{State: Committed}, {State: Held, Recovery: RecoveryFailedHeld, OperatorOpen: true}},
			PhonePoll{Status: PhoneProcessing, PollAfterMS: 3000, TotalSegments: 2, ProcessedSegments: 1, FailedSegments: 1}},
	} {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			in := phonePollInput(tt.siblings...)
			in.Now, in.HeldTerminalEnabled = now, true
			checkPhonePoll(t, in, tt.want)
		})
	}
}

func checkPhonePoll(t *testing.T, in PhonePollInput, want PhonePoll) {
	t.Helper()
	if want.Access == "" {
		want.Access, want.JobID, want.Lane, want.TotalFiles = PollAllowed, in.JobID, in.Lane, in.TotalFiles
		if want.Errors == nil {
			want.Errors = []string{}
		}
	}
	got := DerivePhonePoll(in)
	if got.Access != want.Access || got.JobID != want.JobID || got.Status != want.Status ||
		got.Lane != want.Lane || got.TotalFiles != want.TotalFiles || got.TotalSegments != want.TotalSegments ||
		got.ProcessedSegments != want.ProcessedSegments || got.SuccessfulSegments != want.SuccessfulSegments ||
		got.FailedSegments != want.FailedSegments || !samePollSlice(got.Errors, want.Errors) ||
		got.Reason != want.Reason || got.IncludeCompletedAt != want.IncludeCompletedAt ||
		!samePollValue(got.CompletedAt, want.CompletedAt) || got.PollAfterMS != want.PollAfterMS ||
		!samePollValue(got.RetryAfter, want.RetryAfter) || !samePollResult(got.Result, want.Result) {
		t.Fatalf("poll = %+v (result %+v), want %+v (result %+v)", got, got.Result, want, want.Result)
	}
}

func samePollResult(got, want *ContentResult) bool {
	if got == nil || want == nil {
		return got == want
	}
	return samePollSlice(got.NewMemories, want.NewMemories) && samePollSlice(got.UpdatedMemories, want.UpdatedMemories) &&
		samePollSlice(got.Errors, want.Errors) && samePollSlice(got.FrameOutcomes, want.FrameOutcomes) &&
		got.TotalSegments == want.TotalSegments && got.FailedSegments == want.FailedSegments &&
		got.HeldSegments == want.HeldSegments && got.Outcome == want.Outcome && got.Reason == want.Reason &&
		got.HeldAudio == want.HeldAudio && got.NoRecoverableSpeechSegments == want.NoRecoverableSpeechSegments &&
		got.SupersededSegments == want.SupersededSegments && got.DeletedOutputSegments == want.DeletedOutputSegments
}

func samePollSlice[T comparable](got, want []T) bool {
	return (got == nil) == (want == nil) && slices.Equal(got, want)
}

func samePollValue[T comparable](got, want *T) bool {
	if got == nil || want == nil {
		return got == want
	}
	return *got == *want
}

func phonePollInput(siblings ...PollSibling) PhonePollInput {
	return PhonePollInput{
		JobID: "synthetic-job", Lane: FreshLane, TotalFiles: 2, Found: true,
		OwnerMatches: true, GenerationMatches: true, Privacy: PollPrivacyClear, Siblings: siblings,
	}
}

func completedContent(total int) *ContentResult {
	return &ContentResult{
		TotalSegments: total, NewMemories: []string{"conversation"}, UpdatedMemories: []string{},
		Errors: []string{}, Outcome: ContentSuccess,
	}
}

func partialContent(total int) *ContentResult {
	return &ContentResult{
		TotalSegments: total, HeldSegments: 1, FailedSegments: 1, NewMemories: []string{"conversation"},
		UpdatedMemories: []string{}, Errors: []string{}, Outcome: ContentPartial,
	}
}
