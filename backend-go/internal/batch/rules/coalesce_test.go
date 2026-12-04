package rules

import (
	"math"
	"testing"
	"time"
)

// Mirrors the cases in backend/tests/unit/test_batch_coalescing_tiers.py:41-49.
func TestCoalescingWindow(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, entitlement string
		lane              Lane
		priority          Priority
		free, backlog     string
		want              time.Duration
	}{
		{"unknown", "", FreshLane, Fresh, "180", "400", time.Minute},
		{"paid", "paid", BackfillLane, Recent, "180", "400", time.Minute},
		{"free", "free", FreshLane, Fresh, "180", "400", 180 * time.Second},
		{"backfill lane", "free", BackfillLane, Fresh, "180", "400", 400 * time.Second},
		{"nonfresh priority", "free", FreshLane, Recent, "180", "400.25", 400*time.Second + 250*time.Millisecond},
		{"cap", "free", FreshLane, Fresh, "901", "", 900 * time.Second},
		{"unset", "free", FreshLane, Fresh, "", "", time.Minute},
		{"short", "free", FreshLane, Fresh, "59.99", "", time.Minute},
		{"infinite", "free", FreshLane, Fresh, "Inf", "", time.Minute},
		{"nan", "free", FreshLane, Fresh, "NaN", "", time.Minute},
		{"malformed", "free", FreshLane, Fresh, "bad", "", time.Minute},
		{"hex", "free", FreshLane, Fresh, "0x1p8", "", time.Minute},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := CoalescingWindow(tc.entitlement, tc.lane, tc.priority, tc.free, tc.backlog); got != tc.want {
				t.Fatalf("window = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestCoalescingSwitchAndDeadline(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		raw  string
		want bool
	}{{"", false}, {"1", false}, {"on", false}, {" TrUE ", true}} {
		if CoalescingEnabled(tc.raw) != tc.want {
			t.Errorf("coalescing flag %q, want %v", tc.raw, tc.want)
		}
	}
	deadline, reserve, invalid := 200.0, 30.0, math.Inf(1)
	for _, tc := range []struct {
		deadline, reserve *float64
		preUnit           bool
		now, want         float64
	}{
		{nil, nil, true, 0, 60}, {nil, nil, false, 0, 0}, {nil, &reserve, true, 0, 0},
		{&deadline, nil, true, 0, 0}, {&deadline, &reserve, false, 0, 60},
		{&deadline, &reserve, false, 160, 10}, {&deadline, &reserve, false, 171, 0},
		{&invalid, &reserve, false, 0, 0},
	} {
		if got := CoalescingHoldBudget(tc.now, tc.deadline, tc.reserve, tc.preUnit); got != tc.want {
			t.Errorf("hold at %g = %g, want %g", tc.now, got, tc.want)
		}
	}
}

func TestCoalescingEligibility(t *testing.T) {
	t.Parallel()
	base := CoalesceEligibility{Target: "target", Device: "device", Session: "session", Language: "en", InputLanguage: "en", SupportedLanguage: true}
	if !EligibleForCoalescing(true, base) || EligibleForCoalescing(false, base) {
		t.Fatal("valid input requires producer enabled")
	}
	for name, mutate := range map[string]func(*CoalesceEligibility){
		"provider":          func(f *CoalesceEligibility) { f.Provider = true },
		"byok":              func(f *CoalesceEligibility) { f.OwnKey = true },
		"native":            func(f *CoalesceEligibility) { f.RecordOrigin = true },
		"manual end":        func(f *CoalesceEligibility) { f.ManualEnd = true },
		"reentry":           func(f *CoalesceEligibility) { f.Drain = true },
		"override decoder":  func(f *CoalesceEligibility) { f.AlternateDecoder = true },
		"capture coverage":  func(f *CoalesceEligibility) { f.CoverageMode = true },
		"untrusted clock":   func(f *CoalesceEligibility) { f.UntrustedCapture = true },
		"receive clock":     func(f *CoalesceEligibility) { f.EarlyReceivedClock = true },
		"language mismatch": func(f *CoalesceEligibility) { f.InputLanguage = "es" },
		"missing target":    func(f *CoalesceEligibility) { f.Target = "" },
	} {
		facts := base
		mutate(&facts)
		if EligibleForCoalescing(true, facts) {
			t.Errorf("%s held unexpectedly", name)
		}
	}
}

// Mirrors the quota, ordering, fixed window and tier cases in
// backend/tests/unit/test_batch_upload_coalescing.py:129-172 and
// backend/tests/unit/test_batch_coalescing_tiers.py:52-130.
func TestCoalescingOfferOrdersAndBoundsMembers(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		edit func(*CoalesceOfferFacts, *CoalescePacking)
		want CoalesceAction
	}{
		{"join touching boundary", nil, CoalesceJoin},
		{"racing prior", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.ExistingJob = "prior" }, CoalesceExisting},
		{"release on overlap", func(_ *CoalesceOfferFacts, p *CoalescePacking) { p.Start-- }, CoalesceRelease},
		{"release on repeated filename", func(_ *CoalesceOfferFacts, p *CoalescePacking) { p.FilenameDigests = []string{"first"} }, CoalesceRelease},
		{"release on stale drainer", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.LastHealthyScan = time.Time{} }, CoalesceRelease},
		{"release on member cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.Members = make([]CoalesceSpan, 4) }, CoalesceRelease},
		{"release on byte cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.Bytes = maxGroupBytes }, CoalesceRelease},
		{"release on file cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.Files = maxGroupFiles }, CoalesceRelease},
		{"release on duration cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.Seconds = 300 }, CoalesceRelease},
		{"wait at deadline", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.ReleaseBy = f.Now }, CoalesceWait},
		{"create after done", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group.State = CoalesceDone }, CoalesceCreate},
		{"new group bypasses global cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group, f.GlobalGroups = nil, 64 }, CoalesceBypass},
		{"new group bypasses owner cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.Group, f.OwnerGroups = nil, 2 }, CoalesceBypass},
		{"join at quota cap", func(f *CoalesceOfferFacts, _ *CoalescePacking) { f.GlobalGroups, f.OwnerGroups = 64, 2 }, CoalesceJoin},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			now := time.Unix(1000, 0)
			head := &CoalesceGroupFacts{State: CoalesceHolding, ReleaseBy: now.Add(time.Second), Members: []CoalesceSpan{{End: 10, FilenameDigests: []string{"first"}}}}
			f := CoalesceOfferFacts{Now: now, LastHealthyScan: now.Add(-5 * time.Second), Group: head}
			p := CoalescePacking{Start: 10, End: 20, Seconds: 10, EncodedBytes: 10, FilenameDigests: []string{"next"}}
			if tc.edit != nil {
				tc.edit(&f, &p)
			}
			got := DecideCoalescing(f, p, "free", 3*time.Minute)
			if got.Action != tc.want {
				t.Fatalf("decision = %+v, want %s", got, tc.want)
			}
			if got.Action == CoalesceJoin && (got.ReleaseBy != head.ReleaseBy || got.Profile != CoalesceLegacy) {
				t.Fatalf("join refreshed deadline or extended without reader proof: %+v", got)
			}
			if got.Action == CoalesceRelease && got.ReleaseBy != now {
				t.Fatalf("predecessor not immediately due: %+v", got)
			}
		})
	}
}

func TestExtendedCoalescingNeedsReaderProofAndBoundedCaptureSpan(t *testing.T) {
	t.Parallel()
	now := time.Unix(1000, 0)
	window := 3 * time.Minute
	f := CoalesceOfferFacts{Now: now, LastHealthyScan: now, ExtendedReadersReady: true}
	p := CoalescePacking{Start: 599, End: 600, Seconds: 1}
	created := DecideCoalescing(f, p, "free", window)
	if created.Profile != CoalesceExtended || created.ReleaseBy != now.Add(window) {
		t.Fatalf("extended create: %+v", created)
	}
	f.Group = &CoalesceGroupFacts{State: CoalesceHolding, Profile: CoalesceExtended, Window: window,
		ReleaseBy: created.ReleaseBy, Seconds: 10, Members: []CoalesceSpan{{End: 10}}}
	if got := DecideCoalescing(f, p, "free", window); got.Action != CoalesceJoin || got.ReleaseBy != created.ReleaseBy {
		t.Fatalf("boundary join: %+v", got)
	}
	p.End++
	if got := DecideCoalescing(f, p, "free", window); got.Action != CoalesceRelease {
		t.Fatalf("capture span over 600s: %+v", got)
	}
	p.End--
	if got := DecideCoalescing(f, p, "paid", window); got.Action != CoalesceRelease {
		t.Fatalf("paid upgrade overtook free predecessor: %+v", got)
	}
}

func TestCoalescingSealKeepsCommittedModeAcrossKillSwitch(t *testing.T) {
	t.Parallel()
	now := time.Unix(10, 0)
	g := CoalesceGroupFacts{State: CoalesceHolding, ReleaseBy: now.Add(time.Second)}
	if _, ok := CoalesceSeal(g, now, true, false); ok {
		t.Fatal("enabled producer drained too early")
	}
	if mode, ok := CoalesceSeal(g, now, false, false); !ok || mode != CoalesceIndividual {
		t.Fatalf("off must drain original uploads: %q, %v", mode, ok)
	}
	if mode, ok := CoalesceSeal(g, g.ReleaseBy, true, false); !ok || mode != CoalesceMerged {
		t.Fatalf("enabled producer at deadline: %q, %v", mode, ok)
	}
	if mode, ok := CoalesceSeal(g, now, false, true); !ok || mode != CoalesceMerged {
		t.Fatalf("committed merged intake must survive off: %q, %v", mode, ok)
	}
	g.State, g.Mode = CoalesceSealed, CoalesceIndividual
	g.LeaseUntil = now.Add(time.Second)
	if _, ok := CoalesceSeal(g, now, true, false); ok {
		t.Fatal("live drain lease admitted a second claim")
	}
	if mode, ok := CoalesceSeal(g, g.LeaseUntil, true, false); !ok || mode != CoalesceIndividual {
		t.Fatalf("individual mode changed after restart: %q, %v", mode, ok)
	}
}
