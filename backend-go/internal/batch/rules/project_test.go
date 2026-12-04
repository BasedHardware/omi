package rules

import (
	"math"
	"slices"
	"testing"
	"time"
)

func TestProjectionDisposition(t *testing.T) {
	t.Parallel()
	now := time.Unix(200000, 0)
	proof := TerminalEmptyEvidence{Version: 1, PayloadOutcome: NoRecoverableSpeech, AudioSeconds: 10.09, DurationSeconds: 10}
	tests := []struct {
		name string
		in   ProjectDispositionInput
		want ProjectDispositionDecision
	}{
		{"speech", ProjectDispositionInput{Outcome: Success}, ProjectDispositionDecision{Action: ProjectAssign}},
		{"silent fast path is already ready", ProjectDispositionInput{Outcome: Silence, SilenceReadSkip: true}, ProjectDispositionDecision{Action: ProjectEmpty, EmptyReady: true}},
		{"record origin uses its empty assignment", ProjectDispositionInput{Outcome: Silence, RecordOrigin: true, SilenceReadSkip: true}, ProjectDispositionDecision{Action: ProjectRecordEmpty}},
		{"native record excludes silent fast path", ProjectDispositionInput{Outcome: Silence, NativeRecord: true, SilenceReadSkip: true}, ProjectDispositionDecision{Action: ProjectEmpty}},
		{"ordinary silence", ProjectDispositionInput{Outcome: Silence}, ProjectDispositionDecision{Action: ProjectEmpty}},
		{"authenticated recovery empty", ProjectDispositionInput{Outcome: NoRecoverableSpeech, TerminalEmpty: proof}, ProjectDispositionDecision{Action: ProjectRecoveredEmpty}},
		{"empty recovery without proof", ProjectDispositionInput{Outcome: NoRecoverableSpeech}, ProjectDispositionDecision{Action: ProjectBlocked}},
		{"empty recovery wrong outcome", ProjectDispositionInput{Outcome: NoRecoverableSpeech, TerminalEmpty: TerminalEmptyEvidence{Version: 1, PayloadOutcome: Silence, AudioSeconds: 10, DurationSeconds: 10}}, ProjectDispositionDecision{Action: ProjectBlocked}},
		{"empty recovery wrong duration", ProjectDispositionInput{Outcome: NoRecoverableSpeech, TerminalEmpty: TerminalEmptyEvidence{Version: 1, PayloadOutcome: NoRecoverableSpeech, AudioSeconds: 10.11, DurationSeconds: 10}}, ProjectDispositionDecision{Action: ProjectBlocked}},
		{"already deleted", ProjectDispositionInput{PrivacyDeleted: true, Outcome: Silence}, ProjectDispositionDecision{Action: ProjectDeleted}},
		{"deleted at assignment", ProjectDispositionInput{Failure: FailureConversationDeleted}, ProjectDispositionDecision{Action: ProjectDeleted}},
		{"superseded", ProjectDispositionInput{Failure: FailureSuperseded}, ProjectDispositionDecision{Action: ProjectSuperseded}},
		{"replay", ProjectDispositionInput{Failure: FailureReplay}, ProjectDispositionDecision{Action: ProjectReplay}},
		{"block is not poison", ProjectDispositionInput{Failure: FailureBlocked, HeadFailure: true}, ProjectDispositionDecision{Action: ProjectBlocked}},
		{"other privacy refusal", ProjectDispositionInput{Failure: FailurePrivacyFence, HeadFailure: true}, ProjectDispositionDecision{Action: ProjectPrivacyFence}},
		{"structural ambiguity", ProjectDispositionInput{Failure: FailureAmbiguousGeneration}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldAmbiguousGeneration}},
		{"conflict hold", ProjectDispositionInput{Failure: FailureConflict, Conflict: ConflictEvidence{Subtype: ConflictProvenanceMismatch}}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldConflict}},
		{"bad payload at assignment", ProjectDispositionInput{Failure: FailureInvalidPayload}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPayloadContract}},
		{"bad payload outside assignment", ProjectDispositionInput{Failure: FailureInvalidPayload, HeadFailure: true}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}},
		{"poison head holds immediately", ProjectDispositionInput{Failure: FailureUnexpected}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}},
		{"fresh writer starts retry clock", ProjectDispositionInput{Failure: FailureConflict, Conflict: ConflictEvidence{Subtype: ConflictLiveTarget}}, ProjectDispositionDecision{Action: ProjectWaitWriter, FirstBlockedAt: now}},
		{"infrastructure starts retry clock", ProjectDispositionInput{Failure: FailureInfrastructure}, ProjectDispositionDecision{Action: ProjectRetry, FirstBlockedAt: now}},
		{"exactly one day still retries", ProjectDispositionInput{Failure: FailureInfrastructure, FirstBlockedAt: now.Add(-24 * time.Hour)}, ProjectDispositionDecision{Action: ProjectRetry}},
		{"writer out of time", ProjectDispositionInput{Failure: FailureConflict, Conflict: ConflictEvidence{Subtype: ConflictLiveTarget}, FirstBlockedAt: now.Add(-24*time.Hour - time.Second)}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}},
		{"infrastructure out of time", ProjectDispositionInput{Failure: FailureInfrastructure, FirstBlockedAt: now.Add(-24*time.Hour - time.Second)}, ProjectDispositionDecision{Action: ProjectHold, HoldReason: HoldPoisonHead}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			tt.in.Now = now
			if got := ProjectionDisposition(tt.in); got != tt.want {
				t.Fatalf("disposition = %+v, want %+v", got, tt.want)
			}
		})
	}
}

func TestProjectionConflictHoldPolicy(t *testing.T) {
	t.Parallel()
	now := time.Unix(500000, 0)
	old, young, bad, zero, fresh := float64(now.Unix()-6*3600-60), float64(now.Unix()-6*3600-59), math.NaN(), 0.0, true
	tests := []struct {
		name string
		in   ConflictEvidence
		want bool
	}{
		{"fresh structural", ConflictEvidence{Subtype: ConflictRedirectCycle, HoldRecovery: true}, true},
		{"legacy discard on fresh waits", ConflictEvidence{Subtype: ConflictRecordTargetDiscarded}, false},
		{"enabled discard on fresh holds", ConflictEvidence{Subtype: ConflictRecordTargetDiscarded, HoldRecovery: true}, true},
		{"enabled ambiguous on fresh holds", ConflictEvidence{Subtype: ConflictLineageAmbiguous, HoldRecovery: true}, true},
		{"legacy backfill uses lane alone", ConflictEvidence{Subtype: ConflictRecordFinalizePending, LateUpload: true}, true},
		{"late provider upload counts", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, FreshCapture: &fresh, LateUpload: true, CaptureAt: &old, DurationSeconds: 60}, true},
		{"capture end still fresh", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, LateUpload: true, CaptureAt: &young, DurationSeconds: 60}, false},
		{"old evidence alone does not make lane late", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, CaptureAt: &old, DurationSeconds: 60}, false},
		{"unknown age waits", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, LateUpload: true, DurationSeconds: 60}, false},
		{"invalid age waits", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, LateUpload: true, CaptureAt: &bad, DurationSeconds: 60}, false},
		{"zero duration waits", ConflictEvidence{Subtype: ConflictLiveTarget, HoldRecovery: true, LateUpload: true, CaptureAt: &zero}, false},
		{"unclassified subtype does not strike", ConflictEvidence{Subtype: ConflictBridgeSource, LateUpload: true}, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			if got := QuarantineAssignmentConflict(tt.in, now); got != tt.want {
				t.Fatalf("hold = %t, want %t", got, tt.want)
			}
		})
	}
}

func TestProjectPartsKeepsOrderAndHold(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name   string
		cursor int64
		state  ProjectionState
		parts  []ProjectionPart
		want   ProjectionDecision
	}{
		{"predecessor pending", 8, ProjectionPending, nil, ProjectionDecision{State: ProjectionPending}},
		{"first unreceipted part", 9, ProjectionPending, nil, ProjectionDecision{State: ProjectionPending, ApplyPartIDs: []string{"a"}}},
		{"retry resumes at the next part", 9, ProjectionPending, []ProjectionPart{{ID: "a"}}, ProjectionDecision{State: ProjectionPending, ApplyPartIDs: []string{"b"}}},
		{"whole unit can advance", 9, ProjectionPending, []ProjectionPart{{ID: "a"}, {ID: "b"}}, ProjectionDecision{State: ProjectionProjected, Advance: true}},
		{"a good sibling part cannot release the hold", 9, ProjectionHeld, []ProjectionPart{{ID: "a"}, {ID: "b"}}, ProjectionDecision{State: ProjectionHeld, HoldReason: "conflict", Advance: true}},
		{"stale replay cannot advance twice", 10, ProjectionProjected, []ProjectionPart{{ID: "a"}, {ID: "b"}}, ProjectionDecision{State: ProjectionProjected}},
		{"erased ordering stub", 9, ProjectionFenced, nil, ProjectionDecision{State: ProjectionFenced, Advance: true}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			in := ProjectionInput{Entry: LogEntry{Sequence: 10}, Head: Head{ProjectedSequence: tt.cursor},
				State: tt.state, PlannedPartIDs: []string{"a", "b"}, AppliedParts: tt.parts, HoldReason: tt.want.HoldReason}
			got := ProjectParts(in)
			if got.State != tt.want.State || got.Advance != tt.want.Advance || got.HoldReason != tt.want.HoldReason ||
				!got.WakeAt.Equal(tt.want.WakeAt) || !slices.Equal(got.ApplyPartIDs, tt.want.ApplyPartIDs) {
				t.Fatalf("progress = %+v, want %+v", got, tt.want)
			}
		})
	}
}
