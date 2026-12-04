package rules

import (
	"slices"
	"testing"
	"time"
)

func TestSettleSiblings(t *testing.T) {
	t.Parallel()
	speech, zero := 2.5, 0.0
	ready := CompletionSibling{
		Sibling:         Sibling{SegmentID: "a", Projected: ProjectionProjected, Outcome: Success},
		BindingVerified: true, Ready: true, SpeechSeconds: &speech,
		Receipts: []CompletionPart{
			{Outputs: []VisibleOutput{{ConversationID: "z", Created: true}, {ConversationID: "b"}}},
			{Outputs: []VisibleOutput{{ConversationID: "a", Created: true}, {ConversationID: "z", Created: true}}},
		},
	}
	silent := CompletionSibling{
		Sibling:         Sibling{SegmentID: "b", Projected: ProjectionProjected, Outcome: Silence},
		BindingVerified: true, Ready: true, SpeechSeconds: &zero, Receipts: []CompletionPart{{}}, StrictSilence: true,
	}
	edited := func(s CompletionSibling, edit func(*CompletionSibling)) CompletionSibling { edit(&s); return s }
	tests := []struct {
		name                string
		second              CompletionSibling
		outcome             ContentOutcome
		reason              StatusReason
		total, held, erased int
		terminalEmpty       int
	}{
		{name: "ready multipart and silent", second: silent, outcome: ContentSuccess, total: 3},
		{name: "assignment receipt cannot stand in for followup", second: edited(silent, func(s *CompletionSibling) { s.Ready = false })},
		{name: "wrong binding", second: edited(silent, func(s *CompletionSibling) { s.BindingVerified = false })},
		{name: "repeated sibling cannot cover missing sibling", second: ready},
		{name: "no validated speech", second: edited(silent, func(s *CompletionSibling) { s.SpeechSeconds = nil })},
		{name: "erased sibling counts without a visible ID", second: edited(silent, func(s *CompletionSibling) { s.Erased = true }), outcome: ContentSuccess, total: 3, erased: 1},
		{name: "terminal empty is successful", second: edited(silent, func(s *CompletionSibling) { s.Outcome = NoRecoverableSpeech }), outcome: ContentSuccess, total: 3, terminalEmpty: 1},
		{name: "held assignment keeps custody even with one ready sibling", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", Projected: ProjectionHeld}, BindingVerified: true, Recovery: RecoveryHeld,
		}, outcome: ContentPartial, total: 3, held: 1},
		{name: "paid recovery failed held", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", State: Held}, BindingVerified: true, Recovery: RecoveryFailedHeld,
		}, outcome: ContentPartial, total: 3, held: 1},
		{name: "expired held input retains partial with missing reason", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", State: Dead}, BindingVerified: true, RetainedReason: RetainedExpired, ArtifactMissing: true,
		}, outcome: ContentPartial, reason: ReasonArtifactMissing, total: 3, held: 1},
		{name: "operator intent can still resolve a hold", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", State: Held}, BindingVerified: true, Recovery: RecoveryFailedHeld, OperatorOpen: true,
		}},
		{name: "recovering sibling is unsettled", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", State: Held}, BindingVerified: true, Recovery: RecoveryRunning,
		}},
		{name: "source deletion part suppresses all sibling IDs", second: edited(silent, func(s *CompletionSibling) {
			s.Receipts = []CompletionPart{{Disposition: PartSourceDeleted}}
		}), outcome: ContentSuccess, reason: ReasonSourceDeleted, total: 3},
		{name: "deletion inside held sibling suppresses partial IDs", second: CompletionSibling{
			Sibling: Sibling{SegmentID: "b", Projected: ProjectionHeld}, BindingVerified: true, Recovery: RecoveryHeld,
			Receipts: []CompletionPart{{Disposition: PartSourceDeleted}},
		}, outcome: ContentPartial, reason: ReasonSourceDeleted, total: 3, held: 1},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			got := SettleSiblings(SettlementInput{Upload: completionUpload("a", "b"), Siblings: []CompletionSibling{ready, tt.second}})
			if tt.outcome == "" {
				if got.Result != nil {
					t.Fatalf("unresolved siblings yielded %+v", got)
				}
				return
			}
			r := got.Result
			if r == nil || r.Outcome != tt.outcome || r.Reason != tt.reason || r.TotalSegments != tt.total ||
				r.HeldSegments != tt.held || r.FailedSegments != tt.held || got.ErasedSiblings != tt.erased ||
				r.NoRecoverableSpeechSegments != tt.terminalEmpty || got.SpeechSeconds != speech || got.UsagePeriod != "2026-11" {
				t.Fatalf("settlement = %+v, result %+v", got, r)
			}
			if got.Publish != (tt.held == 0 && tt.reason != ReasonSourceDeleted) ||
				got.Partial != (tt.held > 0) || (len(got.RetentionIDs) == 0) != got.Partial {
				t.Fatalf("publication / retention = %+v", got)
			}
			if tt.reason == ReasonSourceDeleted {
				if len(r.NewMemories)+len(r.UpdatedMemories) > 0 {
					t.Fatalf("deletion exposed IDs: %+v", r)
				}
			} else if !slices.Equal(r.NewMemories, []string{"a", "z"}) || !slices.Equal(r.UpdatedMemories, []string{"b"}) {
				t.Fatalf("visible IDs = %+v", r)
			}
		})
	}
}

func TestSettlePartialReplayKeepsChargeChain(t *testing.T) {
	t.Parallel()
	held := CompletionSibling{
		Sibling: Sibling{SegmentID: "a", State: Held}, BindingVerified: true, Recovery: RecoveryFailedHeld,
	}
	in := SettlementInput{Upload: completionUpload("a"), Siblings: []CompletionSibling{held}}
	first := SettleSiblings(in)
	if first.Result == nil || !first.Partial || first.ReplayPartial {
		t.Fatalf("first settlement = %+v", first)
	}
	in.Existing, in.PartialLedger = first.Result, true
	replay := SettleSiblings(in)
	if !replay.ReplayPartial {
		t.Fatalf("identical partial = %+v", replay)
	}
	in.Siblings[0].ArtifactMissing = true
	changed := SettleSiblings(in)
	if changed.ReplayPartial || changed.Result == nil || changed.Result.Reason != ReasonArtifactMissing {
		t.Fatalf("changed partial = %+v", changed)
	}
}

func TestSettleCompletedReplayRepairsDeletedOutputs(t *testing.T) {
	t.Parallel()
	previous := completedContent(4)
	speech := 1.5
	for _, tt := range []struct {
		name        string
		receipt     CompletionPart
		wantReason  StatusReason
		wantDeleted int
		wantPublish bool
	}{
		{"ordinary replay keeps the ledger result", CompletionPart{}, "", 0, true},
		{"source deletion removes prior IDs", CompletionPart{Disposition: PartSourceDeleted}, ReasonSourceDeleted, 0, false},
		{"output deletion keeps the old result counts", CompletionPart{Disposition: PartOutputDeleted, ConversationDeleted: true}, "", 1, true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			got := SettleSiblings(SettlementInput{
				Upload: completionUpload("a"), Existing: previous,
				Siblings: []CompletionSibling{{
					Sibling:         Sibling{SegmentID: "a", Projected: ProjectionProjected},
					BindingVerified: true, Ready: true, SpeechSeconds: &speech, Receipts: []CompletionPart{tt.receipt},
				}},
			})
			r := got.Result
			if r == nil || r.TotalSegments != 4 || r.Reason != tt.wantReason || r.DeletedOutputSegments != tt.wantDeleted ||
				got.Publish != tt.wantPublish || len(previous.NewMemories) != 1 {
				t.Fatalf("replay = %+v, result %+v, previous %+v", got, r, previous)
			}
			expectedIDs := 0
			if tt.receipt.Disposition == PartAssigned {
				expectedIDs = 1
			}
			if len(r.NewMemories) != expectedIDs {
				t.Fatalf("visible IDs = %v, want %d", r.NewMemories, expectedIDs)
			}
		})
	}
}

func TestSettleSiblingsZeroSpeechShortcut(t *testing.T) {
	t.Parallel()
	zero := 0.0
	for _, tt := range []struct {
		name    string
		in      SettlementInput
		sibling CompletionSibling
		want    bool
	}{
		{name: "ordinary silence", sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}}}, want: true},
		{name: "missing strict evidence", sibling: CompletionSibling{Receipts: []CompletionPart{{}}}},
		{name: "partial ledger", in: SettlementInput{PartialLedger: true}, sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}}}},
		{name: "previously charged", in: SettlementInput{PriorCharge: 5}, sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}}}},
		{name: "record-origin", in: SettlementInput{RecordOrigin: true}, sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}}}},
		{name: "native record", in: SettlementInput{NativeRecord: true}, sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}}}},
		{name: "multipart", sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{}, {}}}},
		{name: "superseded", sibling: CompletionSibling{StrictSilence: true, Receipts: []CompletionPart{{Disposition: PartSuperseded}}}},
	} {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			tt.sibling.Sibling = Sibling{SegmentID: "a", Projected: ProjectionProjected, Outcome: Silence}
			tt.sibling.Ready, tt.sibling.BindingVerified, tt.sibling.SpeechSeconds = true, true, &zero
			tt.in.Upload, tt.in.Siblings = completionUpload("a"), []CompletionSibling{tt.sibling}
			got := SettleSiblings(tt.in)
			if got.Result == nil || got.ZeroSpeech != tt.want {
				t.Fatalf("settlement = %+v, want shortcut %t", got, tt.want)
			}
		})
	}
}

func TestSettleUsageIdempotence(t *testing.T) {
	t.Parallel()
	now := time.Unix(800000, 0)
	recent := UsageBoundary{Seconds: 2.7509, At: now.Add(-24 * time.Hour)}
	old := UsageBoundary{Seconds: 2.7509, At: now.Add(-6*time.Hour*24 - time.Second)}
	first := SpeechStep{OnceKey: "content", Milliseconds: 2750}
	remainder := SpeechStep{OnceKey: "content:2750", Milliseconds: 1550}
	tests := []struct {
		name   string
		in     UsageInput
		commit bool
		billed int64
		steps  []SpeechStep
	}{
		{name: "first charge preserves historical key", in: UsageInput{SpeechSeconds: 2.7509}, commit: true, billed: 2, steps: []SpeechStep{first}},
		{name: "partial replay reissues recent key only", in: UsageInput{SpeechSeconds: 2.7509, PriorCharge: 2.7509, PartialLedger: true, ReplayPartial: true, Boundaries: []UsageBoundary{recent}}, steps: []SpeechStep{first}},
		{name: "redrive charges only endpoint difference and repairs recent step", in: UsageInput{SpeechSeconds: 4.3009, PriorCharge: 2.7509, PartialLedger: true, Boundaries: []UsageBoundary{recent}}, commit: true, billed: 2, steps: []SpeechStep{first, remainder}},
		{name: "expired key is never reissued", in: UsageInput{SpeechSeconds: 4.3009, PriorCharge: 2.7509, PartialLedger: true, Boundaries: []UsageBoundary{old}}, commit: true, billed: 2, steps: []SpeechStep{remainder}},
		{name: "legacy charge age is unknown", in: UsageInput{SpeechSeconds: 4.3009, PriorCharge: 2.7509, PartialLedger: true}, commit: true, billed: 2, steps: []SpeechStep{remainder}},
		{name: "complete replay makes no charge", in: UsageInput{SpeechSeconds: 4.3009, Completed: true}},
		{name: "delete suppresses all charges", in: UsageInput{SpeechSeconds: 4.3009, PartialLedger: true, Boundaries: []UsageBoundary{recent}, SourceDeleted: true}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			tt.in.Now, tt.in.RetentionSeconds, tt.in.ContentID = now, 8*86400, "content"
			got := SettleUsage(tt.in)
			if got.Commit != tt.commit || got.BilledSeconds != tt.billed || !slices.Equal(got.FairUse, tt.steps) {
				t.Fatalf("usage = %+v, want commit %v billed %d steps %+v", got, tt.commit, tt.billed, tt.steps)
			}
		})
	}
}

func completionUpload(ids ...string) Upload {
	upload := Upload{UsagePeriod: "2026-11"}
	for _, id := range ids {
		upload.Units = append(upload.Units, Unit{Key: UnitKey{SegmentID: id}})
	}
	return upload
}
