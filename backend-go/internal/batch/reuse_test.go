package batch

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func aliasFixture() (SourceAliasProposal, SourceAliasPrepareFacts) {
	now := time.Unix(1000, 0)
	audio, result := ObjectRef{URI: "audio", Generation: 1}, ObjectRef{URI: "canonical-result", Generation: 2}
	unit := Unit{Key: UnitKey{OwnerID: "owner", Epoch: 1, SegmentID: strings.Repeat("a", 64)}, UploadID: "upload",
		Position: rules.Position{CaptureAt: 390}, DurationSeconds: 10, Audio: audio,
		PrivacyGeneration: 3, RequiresAdmission: true, Route: rules.Provider, CustodyDeadline: now.Add(time.Hour)}
	identity := rules.SourceIdentity{Unit: unit, Key: strings.Repeat("b", 64)}
	primary := rules.SourcePrimary{Unit: unit.Key, SourceKey: identity.Key, PrivacyGeneration: 3, Complete: true,
		ExpiresAt: now.Add(time.Hour), ConversationIDs: []string{"canonical-output"}}
	canonical := rules.SourceCanonical{
		Primary: primary, Identity: identity, State: rules.Committed, ResultMatchesLog: true,
		Projection: rules.SourceProjection{Ready: true}, Result: ResultReceipt{Object: result, Outcome: rules.Silence},
		BindingOwnerID: "owner", BindingJobID: "canonical-job", LedgerJobID: "canonical-job", LedgerStatus: "completed",
		AudioArtifact:  rules.SourceArtifact{Ref: audio, OwnerID: "owner", PrivacyGeneration: 3},
		ResultArtifact: rules.SourceArtifact{Ref: result, OwnerID: "owner", PrivacyGeneration: 3},
	}
	identity.Unit.Key.SegmentID = "alias"
	identity.Unit.Audio = ObjectRef{URI: "alias-audio", Generation: 3}
	return SourceAliasProposal{
		Source: identity, Marker: SourceAliasMarker{Version: 1, SourceKey: identity.Key, CanonicalSegmentID: strings.Repeat("a", 64)},
		ResultObject: ObjectRef{URI: "alias-marker", Generation: 4},
	}, SourceAliasPrepareFacts{Canonical: canonical, Now: now, OwnArtifactsReserved: true, AuthorityVerified: true}
}

func TestAliasConfirmationRetriesOnLostProof(t *testing.T) {
	t.Parallel()
	for name, change := range map[string]func(*SourceAliasProposal, *SourceAliasPrepareFacts){
		"authority changed":      func(_ *SourceAliasProposal, f *SourceAliasPrepareFacts) { f.AuthorityVerified = false },
		"ledger changed":         func(_ *SourceAliasProposal, f *SourceAliasPrepareFacts) { f.Canonical.LedgerStatus = "partial" },
		"marker changed":         func(p *SourceAliasProposal, _ *SourceAliasPrepareFacts) { p.Marker.CanonicalSegmentID = "other" },
		"marker lost":            func(p *SourceAliasProposal, _ *SourceAliasPrepareFacts) { p.ResultObject = ObjectRef{} },
		"stage reservation lost": func(_ *SourceAliasProposal, f *SourceAliasPrepareFacts) { f.OwnArtifactsReserved = false },
		"segment owned":          func(_ *SourceAliasProposal, f *SourceAliasPrepareFacts) { f.ExistingAliasUnit = true },
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			p, f := aliasFixture()
			change(&p, &f)
			if got, err := ConfirmSourceAlias(p, f, true); got.State != "" || !errors.Is(err, ErrSourceAliasChanged) {
				t.Fatalf("stale source produced %+v, %v", got, err)
			}
		})
	}
	p, f := aliasFixture()
	if _, err := ConfirmSourceAlias(p, f, false); !errors.Is(err, ErrSourceAliasChanged) {
		t.Fatalf("off after staging did not retry: %v", err)
	}
}

// Mirrors backend/tests/unit/test_batch_pipeline_source_reuse.py:306-327,513-563.
// Both paid queues are checked through real Postgres claims, even when the
// original per-unit route is provider and the canonical result is silence.
func TestReusedSourceProducesNoPaidRequest(t *testing.T) {
	t.Parallel()
	h := queuetest.Open(t, queuetest.Policy(), Declarations()...)
	p, f := aliasFixture()
	admitted, err := ConfirmSourceAlias(p, f, true)
	if err != nil || admitted.State != rules.ResultReady || admitted.Unit.RequiresAdmission || !admitted.Unit.FreshCapture ||
		admitted.Unit.Audio != p.Source.Unit.Audio || len(admitted.Unit.SourceConversationIDs) != 1 ||
		admitted.Unit.SourceConversationIDs[0] != "canonical-output" || admitted.Result.Object != p.ResultObject ||
		admitted.Result.Outcome != rules.Success {
		t.Fatalf("alias preparation = %+v, %v", admitted, err)
	}
	job, err := SourceAliasActivationJob(admitted)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := h.Store.Enqueue(t.Context(), job); err != nil {
		t.Fatal(err)
	}
	paidKinds := []string{string(KindProvider), string(KindComputeFresh), string(KindComputeRecent), string(KindComputeDeep)}
	if got, err := h.Store.LeaseExternal(t.Context(), paidKinds, 1); err != nil || len(got) != 0 {
		t.Fatalf("alias reached paid claim: %v, %v", got, err)
	}
	if got, err := h.Store.LeaseExternal(t.Context(), []string{string(KindCommit)}, 1); err != nil || len(got) != 1 || got[0].Key != job.Key {
		t.Fatalf("alias commit obligation = %v, %v", got, err)
	}
}
