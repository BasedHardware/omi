package rules

import (
	"slices"
	"testing"
)

func TestVendorAttemptBoundsAndAmbiguity(t *testing.T) {
	t.Parallel()
	twoBillable := []VendorAttempt{
		{Number: 1, Service: VendorModulate, Outcome: VendorTimeout, FailureConfirmed: true},
		{Number: 2, Service: VendorSoniox, Outcome: VendorEmptyValidated},
	}
	fullRefusals := []VendorAttempt{
		{Number: 1, Service: VendorModulate, Outcome: VendorCreditRefusal},
		{Number: 2, Service: VendorModulate, Outcome: VendorRateLimited},
		{Number: 3, Service: VendorSoniox, Outcome: VendorCreditRefusal},
		{Number: 4, Service: VendorModulate, Outcome: VendorRateLimited},
	}
	for _, tc := range []struct {
		name     string
		attempts []VendorAttempt
		service  VendorService
		want     int
	}{
		{"first Soniox allowed", nil, VendorSoniox, 1},
		{"unknown service", nil, "other", 0},
		{"known vendor-side failure can fail over", twoBillable[:1], VendorSoniox, 2},
		{"same vendor is already paid", twoBillable[:1], VendorModulate, 0},
		{"two paid vendor attempts", twoBillable, VendorSoniox, 0},
		{"no gaps in history", []VendorAttempt{{Number: 2, Service: VendorModulate, Outcome: VendorRateLimited}}, VendorSoniox, 0},
		{"no rerun when result exists", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorSilence}}, VendorSoniox, 0},
		{"running intent holds", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorRunning}}, VendorSoniox, 0},
		{"abandoned always holds", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorAbandoned}}, VendorSoniox, 0},
		{"unconfirmed timeout holds", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorTimeout}}, VendorSoniox, 0},
		{"ambiguous timeout holds", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorTimeout, Ambiguous: true}}, VendorSoniox, 0},
		{"local failure holds", []VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorLocalFailure}}, VendorSoniox, 0},
		{"unbilled refusal did not spend the service", fullRefusals[:1], VendorModulate, 2},
		{"trailing refusal can be replaced at cap", fullRefusals, VendorSoniox, 4},
		{"trailing billable failure cannot be replaced", append(slices.Clone(fullRefusals[:3]),
			VendorAttempt{Number: 4, Service: VendorModulate, Outcome: VendorError5xx, FailureConfirmed: true}), VendorSoniox, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := NextVendorAttempt(tc.attempts, tc.service); got != tc.want {
				t.Fatalf("next attempt = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestVendorPaidReservationSettlement(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name                          string
		created, reserved, lookup, ok bool
		want                          PaidAttemptAction
	}{
		{"new reservation may send", true, true, false, false, PaidSubmit},
		{"existing reservation only recovers same operation", false, true, false, false, PaidRecover},
		{"missing reply holds after recovery", false, true, true, false, PaidHold},
		{"recovered result settles", false, true, true, true, PaidUse},
		{"committed valid result reused", false, false, false, true, PaidUse},
		{"absent valid reservation holds", false, false, false, false, PaidHold},
		{"claimed new without reservation holds", true, false, false, false, PaidHold},
		{"new reservation with failed lookup must hold", true, true, true, false, PaidHold},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := DecidePaidAttempt(tc.created, tc.reserved, tc.lookup, tc.ok); got != tc.want {
				t.Fatalf("paid action = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestVendorWorkSlotWaitParkAndHold(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name       string
		candidates []VendorAvailability
		attempts   []VendorAttempt
		want       VendorWorkDecision
	}{
		{"use first available vendor",
			[]VendorAvailability{{VendorSoniox, true, true}, {VendorModulate, true, true}}, nil,
			VendorWorkDecision{Action: VendorStart, Service: VendorSoniox, Attempt: 1}},
		{"try next if preferred full",
			[]VendorAvailability{{VendorModulate, false, false}, {VendorSoniox, true, true}}, nil,
			VendorWorkDecision{Action: VendorStart, Service: VendorSoniox, Attempt: 1}},
		{"wait for slot before parking",
			[]VendorAvailability{{VendorModulate, true, false}, {VendorSoniox, false, true}}, nil,
			VendorWorkDecision{Action: VendorWait, Service: VendorSoniox}},
		{"park before spend when all refused",
			[]VendorAvailability{{VendorModulate, true, false}, {VendorSoniox, true, false}}, nil,
			VendorWorkDecision{Action: VendorPark, WaitingFor: []VendorService{VendorModulate, VendorSoniox}}},
		{"terminal hold on ambiguous paid attempt",
			[]VendorAvailability{{VendorSoniox, true, true}},
			[]VendorAttempt{{Number: 1, Service: VendorModulate, Outcome: VendorTimeout, Ambiguous: true}},
			VendorWorkDecision{Action: VendorHold}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := DecideVendorWork(tc.attempts, tc.candidates)
			if got.Action != tc.want.Action || got.Service != tc.want.Service || got.Attempt != tc.want.Attempt ||
				!slices.Equal(got.WaitingFor, tc.want.WaitingFor) {
				t.Fatalf("work = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestVendorSpeechSkipAndBilling(t *testing.T) {
	t.Parallel()
	zero, short, boundary := 0.0, 1.0, 2.0
	for _, tc := range []struct {
		name      string
		speech    *float64
		threshold float64
		want      bool
	}{
		{"unknown never skips", nil, 2, false}, {"true zero skips with threshold disabled", &zero, 0, true},
		{"short speech skips", &short, 2, true}, {"boundary does not skip", &boundary, 2, false},
		{"threshold disabled", &short, 0, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := VendorSkipsSpeech(tc.speech, tc.threshold); got != tc.want {
				t.Fatalf("skips = %v, want %v", got, tc.want)
			}
		})
	}
	for _, tc := range []struct {
		outcome VendorAttemptOutcome
		seconds float64
		billed  bool
	}{
		{VendorSilence, 0, false}, {VendorSilence, 10, true}, {VendorCreditRefusal, 10, false},
		{VendorRateLimited, 10, false}, {VendorInvalidResponse, 10, true},
	} {
		if VendorAttemptBillable(VendorAttempt{Outcome: tc.outcome, AudioSeconds: tc.seconds}) != tc.billed {
			t.Errorf("outcome %q, seconds %.1f, want billed=%v", tc.outcome, tc.seconds, tc.billed)
		}
	}
}

func TestVendorSlotRetryJitter(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		fraction, seconds float64
		valid             bool
	}{
		{0, 5, true}, {0.5, 7.5, true}, {0.99, 9.95, true},
		{-0.1, 0, false}, {1, 0, false},
	} {
		got, err := VendorSlotRetryDelay(tc.fraction)
		if got != tc.seconds || (err == nil) != tc.valid {
			t.Errorf("jitter %.2f: got %v, %v, want %v seconds valid=%v", tc.fraction, got, err, tc.seconds, tc.valid)
		}
	}
}

func TestVendorRouteTableContracts(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		edit func(*VendorRouteTable)
		ok   bool
	}{
		{"ordered table", func(*VendorRouteTable) {}, true},
		{"cheapest without prices", func(v *VendorRouteTable) { v.Selection = "cheapest" }, false},
		{"no default row", func(v *VendorRouteTable) { v.Rows = v.Rows[1:] }, false},
		{"duplicate language row", func(v *VendorRouteTable) { v.Rows = append(v.Rows, v.Rows[0]) }, false},
		{"duplicate route", func(v *VendorRouteTable) { v.Rows[0].Options = append(v.Rows[0].Options, v.Rows[0].Options[0]) }, false},
		{"GPU declared for unsupported language", func(v *VendorRouteTable) { v.Rows[1].Options[0].Route = RouteGPU }, false},
		{"route without config", func(v *VendorRouteTable) { delete(v.Routes, RouteSoniox) }, false},
		{"row with failover-only route", func(v *VendorRouteTable) {
			v.Routes[RouteSoniox] = VendorRouteConfig{FailoverOnly: true, SpeakerTurns: "discard"}
		}, false},
		{"GPU spend cap", func(v *VendorRouteTable) {
			limit := 2.0
			v.Routes[RouteGPU] = VendorRouteConfig{DailyAudioHoursCap: &limit, SpeakerTurns: "discard"}
		}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			table := vendorTableFixture()
			tc.edit(&table)
			if err := ValidateVendorRouteTable(table); (err == nil) != tc.ok {
				t.Fatalf("validation = %v, want valid=%v", err, tc.ok)
			}
		})
	}
}

func TestVendorRouteCapabilitiesAndCandidates(t *testing.T) {
	t.Parallel()
	table := vendorTableFixture()
	for _, tc := range []struct {
		language string
		want     []VendorRoute
	}{
		{"JA-JP", []VendorRoute{RouteSoniox}}, // Exact language beats capability class.
		{"zh", []VendorRoute{RouteModulate}},  // Unsupported capability row.
		{"en_US", []VendorRoute{RouteGPU, RouteModulate}},
		{"", []VendorRoute{RouteGPU, RouteModulate}},
	} {
		options := CapableVendorRoutes(table, tc.language)
		routes := make([]VendorRoute, 0, len(options))
		for _, option := range options {
			routes = append(routes, option.Route)
		}
		if !slices.Equal(routes, tc.want) {
			t.Errorf("language %q: routes = %v, want %v", tc.language, routes, tc.want)
		}
	}
	table.Routes[RouteModulate] = VendorRouteConfig{SpeakerTurns: "discard", FailoverOnly: true}
	listed := []VendorService{VendorModulate, "gpu", VendorModulate, VendorSoniox}
	if got := VendorCandidates(VendorSoniox, listed, true); !slices.Equal(got, []VendorService{VendorSoniox, VendorModulate}) {
		t.Errorf("failover candidates = %v", got)
	}
	if got := VendorCandidates(VendorSoniox, listed, false); !slices.Equal(got, []VendorService{VendorSoniox}) {
		t.Errorf("unarmed failover candidates = %v", got)
	}
}

func vendorTableFixture() VendorRouteTable {
	gpu := VendorRouteOption{RouteGPU, "accepted", "legacy_parity"}
	modulate := VendorRouteOption{RouteModulate, "accepted", "legacy_parity"}
	soniox := VendorRouteOption{RouteSoniox, "accepted", "eval"}
	return VendorRouteTable{
		SchemaVersion: 1, Version: "fixture", Selection: "ordered",
		Routes: map[VendorRoute]VendorRouteConfig{
			RouteGPU: {SpeakerTurns: "discard"}, RouteModulate: {SpeakerTurns: "discard"},
			RouteSoniox: {SpeakerTurns: "discard"},
		},
		Rows: []VendorRouteRow{
			{defaultRow, []VendorRouteOption{gpu, modulate}}, {"ja", []VendorRouteOption{soniox}},
			{gpuUnsupported, []VendorRouteOption{modulate}},
		},
	}
}
