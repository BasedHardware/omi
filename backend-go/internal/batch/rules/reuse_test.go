package rules

import (
	"slices"
	"testing"
	"time"
)

func TestSourceReuseSwitchAndDecoderEligibility(t *testing.T) {
	t.Parallel()
	if !SourceReuseEnabled(nil) {
		t.Fatal("unset source reuse is on")
	}
	for _, tc := range []struct {
		raw  string
		want bool
	}{{"", false}, {" True ", true}, {"1", true}, {"on", true}, {"yes", true}, {"off", false}, {"2", false}} {
		if SourceReuseEnabled(&tc.raw) != tc.want {
			t.Errorf("source flag %q, want %v", tc.raw, tc.want)
		}
	}
	base := SourceDecodeFacts{FileCount: 64, Device: "device", AllFilenamesProveClock: true}
	if !EligibleForSourceDecode(true, base) || EligibleForSourceDecode(false, base) {
		t.Fatal("valid exact-file packing requires enabled reuse")
	}
	for name, mutate := range map[string]func(*SourceDecodeFacts){
		"too many files":    func(f *SourceDecodeFacts) { f.FileCount++ },
		"no device":         func(f *SourceDecodeFacts) { f.Device = "" },
		"native":            func(f *SourceDecodeFacts) { f.RecordOrigin = true },
		"target":            func(f *SourceDecodeFacts) { f.ExplicitTarget = true },
		"sampled":           func(f *SourceDecodeFacts) { f.Sampled = true },
		"coalesced":         func(f *SourceDecodeFacts) { f.Coalesced = true },
		"alternate decoder": func(f *SourceDecodeFacts) { f.AlternateDecoder = true },
		"coverage":          func(f *SourceDecodeFacts) { f.CoverageClaims = true },
		"session":           func(f *SourceDecodeFacts) { f.Session = true },
		"clock policy":      func(f *SourceDecodeFacts) { f.ClockPolicy = true },
		"unproven clock":    func(f *SourceDecodeFacts) { f.AllFilenamesProveClock = false },
	} {
		facts := base
		mutate(&facts)
		if EligibleForSourceDecode(true, facts) {
			t.Errorf("%s got an exact source key", name)
		}
	}
}

func sourceTestFacts(now time.Time) (SourceIdentity, SourceCanonical) {
	audio, result := ObjectRef{URI: "audio", Generation: 1}, ObjectRef{URI: "result", Generation: 2}
	unit := Unit{Key: UnitKey{OwnerID: "owner", Epoch: 2, SegmentID: "canonical"}, Audio: audio,
		PrivacyGeneration: 3, Position: Position{CaptureAt: 100}, DurationSeconds: 10, CaptureSourceID: "source"}
	identity := SourceIdentity{Unit: unit, Key: "exact-key"}
	primary := SourcePrimary{Unit: unit.Key, SourceKey: identity.Key, PrivacyGeneration: 3, Complete: true,
		ExpiresAt: now.Add(time.Minute), ConversationIDs: []string{"output", "source"}}
	c := SourceCanonical{
		Primary: primary, Identity: identity, State: Committed, ResultMatchesLog: true,
		Projection: SourceProjection{Ready: true}, Parts: []SourceProjection{{Ready: true}},
		Result: ResultReceipt{Object: result, Outcome: Success}, BindingOwnerID: "owner",
		BindingJobID: "job", LedgerJobID: "job", LedgerStatus: "completed",
		AudioArtifact:  SourceArtifact{Ref: audio, OwnerID: "owner", PrivacyGeneration: 3},
		ResultArtifact: SourceArtifact{Ref: result, OwnerID: "owner", PrivacyGeneration: 3},
	}
	identity.Unit.Key.SegmentID = "new"
	identity.Unit.CaptureSourceID = "other"
	return identity, c
}

// backend/tests/unit/test_batch_pipeline_source_reuse.py:387-408,921-932.
func TestSourceReuseRequiresExactSettledLiveCanonical(t *testing.T) {
	t.Parallel()
	now := time.Unix(150, 0)
	for name, mutate := range map[string]func(*SourceIdentity, *SourceCanonical){
		"uncovered tail":     func(i *SourceIdentity, _ *SourceCanonical) { i.Key = "new-file" },
		"owner":              func(i *SourceIdentity, _ *SourceCanonical) { i.Unit.Key.OwnerID = "different" },
		"epoch":              func(i *SourceIdentity, _ *SourceCanonical) { i.Unit.Key.Epoch++ },
		"generation":         func(i *SourceIdentity, _ *SourceCanonical) { i.Unit.PrivacyGeneration++ },
		"capture":            func(i *SourceIdentity, _ *SourceCanonical) { i.Unit.Position.CaptureAt++ },
		"duration":           func(i *SourceIdentity, _ *SourceCanonical) { i.Unit.DurationSeconds++ },
		"self":               func(i *SourceIdentity, c *SourceCanonical) { i.Unit.Key = c.Identity.Unit.Key },
		"expired source":     func(_ *SourceIdentity, c *SourceCanonical) { c.Primary.ExpiresAt = now },
		"partial source":     func(_ *SourceIdentity, c *SourceCanonical) { c.Primary.Complete = false },
		"canonical alias":    func(_ *SourceIdentity, c *SourceCanonical) { c.Alias = true },
		"uncommitted":        func(_ *SourceIdentity, c *SourceCanonical) { c.State = ResultReady },
		"changed result":     func(_ *SourceIdentity, c *SourceCanonical) { c.ResultMatchesLog = false },
		"erased projection":  func(_ *SourceIdentity, c *SourceCanonical) { c.ProjectionErased = true },
		"blocked part":       func(_ *SourceIdentity, c *SourceCanonical) { c.Parts[0].PrivacyReason = "fenced" },
		"processing ledger":  func(_ *SourceIdentity, c *SourceCanonical) { c.LedgerStatus = "processing" },
		"partial ledger":     func(_ *SourceIdentity, c *SourceCanonical) { c.LedgerStatus = "partial" },
		"ledger job changed": func(_ *SourceIdentity, c *SourceCanonical) { c.LedgerJobID = "other" },
		"failed result":      func(_ *SourceIdentity, c *SourceCanonical) { c.Result.Outcome = NoRecoverableSpeech },
		"gone audio":         func(_ *SourceIdentity, c *SourceCanonical) { c.AudioArtifact.CleanupAfter = now },
		"result pending":     func(_ *SourceIdentity, c *SourceCanonical) { c.ResultArtifact.WritePending = true },
		"object replaced":    func(_ *SourceIdentity, c *SourceCanonical) { c.ResultArtifact.Ref.Generation++ },
		"artifact erasure":   func(_ *SourceIdentity, c *SourceCanonical) { c.AudioArtifact.ErasureRequested = true },
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			i, c := sourceTestFacts(now)
			mutate(&i, &c)
			if ExactSource(true, i, c, now, "") {
				t.Fatal("unproven canonical source reused")
			}
		})
	}
	i, c := sourceTestFacts(now)
	for _, outcome := range []Outcome{Success, Silence} {
		c.Result.Outcome = outcome
		if !ExactSource(true, i, c, now, "canonical") || ExactSource(false, i, c, now, "canonical") ||
			ExactSource(true, i, c, now, "replaced") {
			t.Errorf("qualified source %q must respect switch and expected canonical binding", outcome)
		}
	}
	if got := SourceDependencies(i.Unit, c); !slices.Equal(got, []string{"other", "output", "source"}) {
		t.Fatalf("privacy subjects = %v", got)
	}
}
