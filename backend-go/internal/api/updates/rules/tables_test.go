package rules_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

func TestReleaseListPlanNeverRecordsOrServesAnIncompleteList(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name        string
		fetch       rules.Fetch
		hasLastGood bool
		want        rules.ListPlan
	}{
		{"a complete list is served, cached and recorded as last good", rules.FetchComplete, false,
			rules.ListPlan{Serve: rules.ListFresh, LiveTTL: rules.ReleaseListLiveTTL, StoreLastGood: true}},
		{"a list cut at the page cap is still served and recorded", rules.FetchCapped, true,
			rules.ListPlan{Serve: rules.ListFresh, LiveTTL: rules.ReleaseListLiveTTL, StoreLastGood: true}},
		{"an empty answer serves the last good list briefly", rules.FetchEmpty, true,
			rules.ListPlan{Serve: rules.ListLastGood, LiveTTL: rules.ReleaseListNegativeTTL}},
		{"an empty answer with no last good list is an answer", rules.FetchEmpty, false,
			rules.ListPlan{Serve: rules.ListEmpty, LiveTTL: rules.ReleaseListNegativeTTL}},
		{"a failed refresh serves the last good list briefly and records nothing", rules.FetchFailed, true,
			rules.ListPlan{Serve: rules.ListLastGood, LiveTTL: rules.ReleaseListNegativeTTL}},
		{"a failed refresh with no last good list is unavailable and caches nothing", rules.FetchFailed, false,
			rules.ListPlan{Serve: rules.ListUnavailable}},
	}
	for _, c := range cases {
		if got := rules.PlanReleaseList(c.fetch, c.hasLastGood); got != c.want {
			t.Errorf("%s: got %+v, want %+v", c.name, got, c.want)
		}
	}
	for _, fetch := range rules.Fetches() {
		for _, hasLastGood := range []bool{false, true} {
			plan := rules.PlanReleaseList(fetch, hasLastGood)
			if plan.StoreLastGood && fetch != rules.FetchComplete && fetch != rules.FetchCapped {
				t.Errorf("fetch %d records a last good list", fetch)
			}
			if fetch == rules.FetchFailed && plan.Serve != rules.ListLastGood && plan.Serve != rules.ListUnavailable {
				t.Errorf("a failed fetch serves %d", plan.Serve)
			}
		}
	}
}

func TestAPageThatFailsMakesTheWholeRefreshFailed(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name         string
		failed       bool
		pages        int
		lastPageFull bool
		matched      int
		want         rules.Fetch
	}{
		{"all pages arrived with matches", false, 3, false, 12, rules.FetchComplete},
		{"a later page failed after earlier pages matched", true, 2, true, 40, rules.FetchFailed},
		{"the first page failed", true, 0, false, 0, rules.FetchFailed},
		{"every page arrived and nothing matched", false, 1, false, 0, rules.FetchEmpty},
		{"the cap was reached on a full page", false, rules.ReleaseListMaxPages, true, 7, rules.FetchCapped},
		{"the cap was reached on a short page", false, rules.ReleaseListMaxPages, false, 7, rules.FetchComplete},
	}
	for _, c := range cases {
		if got := rules.ClassifyPages(c.failed, c.pages, c.lastPageFull, c.matched); got != c.want {
			t.Errorf("%s: got %d, want %d", c.name, got, c.want)
		}
	}
}

func TestLastGoodAgeIsUnknownWithoutARecordedTimeNeverZero(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	if age, known := rules.LastGoodAge("2026-12-10T11:00:00Z", now); !known || age != time.Hour {
		t.Errorf("recorded an hour ago: age=%v known=%v", age, known)
	}
	if age, known := rules.LastGoodAge("2026-12-10T13:00:00Z", now); !known || age != 0 {
		t.Errorf("recorded in the future clamps to zero: age=%v known=%v", age, known)
	}
	for _, recorded := range []string{"", "yesterday"} {
		if _, known := rules.LastGoodAge(recorded, now); known {
			t.Errorf("%q: age must be unknown", recorded)
		}
	}
}

func TestACachedPointerOlderThanOneAlreadyServedIsNotAccepted(t *testing.T) {
	t.Parallel()
	if !rules.AcceptCached(5, 5) || !rules.AcceptCached(6, 5) || rules.AcceptCached(4, 5) {
		t.Error("a cached pointer is accepted exactly when its generation is not below the floor")
	}
}

func TestAppChannelIsBetaStoreOrUnknown(t *testing.T) {
	t.Parallel()
	cases := [][2]string{{"beta", "beta"}, {" BETA ", "beta"}, {"store", "store"}, {"", "unknown"}, {"alpha", "unknown"}}
	for _, c := range cases {
		if got := rules.AppChannel(c[0]); got != c[1] {
			t.Errorf("AppChannel(%q) = %q, want %q", c[0], got, c[1])
		}
	}
}

func control(tag string, build, generation int64, enabled bool) *rules.Control {
	return &rules.Control{PromotionEnabled: enabled, ReservedTag: tag, ReservedBuild: build, ControlGeneration: generation}
}

func TestReservationOnlyRollsForwardAndNeverEnablesPromotion(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	cases := []struct {
		name        string
		current     *rules.Control
		tag         string
		wantChanged bool
		wantGen     int64
		wantRefused string
	}{
		{"the first reservation creates the control with promotion disabled", nil, "v1.2.3+10-macos", true, 1, ""},
		{"reserving the reserved tag again changes nothing", control("v1.2.3+10-macos", 10, 4, true), "v1.2.3+10-macos", false, 4, ""},
		{"a higher build of the same version advances the generation", control("v1.2.3+10-macos", 10, 4, true), "v1.2.3+11-macos", true, 5, ""},
		{"a lower build is refused", control("v1.2.3+10-macos", 10, 4, true), "v1.2.4+9-macos", false, 0, "invalid_update_state"},
		{"the same build under another version is refused", control("v1.2.3+10-macos", 10, 4, true), "v1.2.4+10-macos", false, 0, "invalid_update_state"},
		{"a higher build of a lower version is refused", control("v1.2.3+10-macos", 10, 4, true), "v1.2.2+11-macos", false, 0, "invalid_update_state"},
		{"a two-part version counts as patch zero", control("v1.2+10-macos", 10, 4, false), "v1.2.0+11-macos", true, 5, ""},
		{"a tag that is not a macOS candidate is refused", nil, "v1.2.3-windows", false, 0, "invalid_update_parameter"},
		{"a paused control with no reservation accepts the first one", control("", 0, 1, false), "v1.2.3+10-macos", true, 2, ""},
	}
	for _, c := range cases {
		next, changed, refusal := rules.Reserve(c.current, c.tag, now)
		if c.wantRefused != "" {
			if refusal == nil || refusal.Refusal.Detail() != c.wantRefused {
				t.Errorf("%s: got %v, want refusal %s", c.name, refusal, c.wantRefused)
			}
			continue
		}
		if refusal != nil || changed != c.wantChanged || next.ControlGeneration != c.wantGen || next.ReservedTag != c.tag {
			t.Errorf("%s: next=%+v changed=%v refusal=%v", c.name, next, changed, refusal)
		}
		if c.current == nil && next.PromotionEnabled {
			t.Errorf("%s: a first reservation must not enable promotion", c.name)
		}
	}
}

func TestAdmissionResumesOnlyWithAReservationAndEveryChangeAdvancesTheGeneration(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	if _, _, refusal := rules.SetAdmission(nil, true, now); refusal == nil {
		t.Error("resuming with no control document must be refused")
	}
	if next, changed, refusal := rules.SetAdmission(nil, false, now); refusal != nil || !changed || next.ControlGeneration != 1 || next.PromotionEnabled {
		t.Errorf("an initial pause is a recorded state: %+v %v %v", next, changed, refusal)
	}
	if _, _, refusal := rules.SetAdmission(control("", 0, 1, false), true, now); refusal == nil {
		t.Error("resuming with no reservation must be refused")
	}
	if next, changed, refusal := rules.SetAdmission(control("v1.2.3+10-macos", 10, 4, false), true, now); refusal != nil || !changed || next.ControlGeneration != 5 || !next.PromotionEnabled {
		t.Errorf("resume: %+v changed=%v refusal=%v", next, changed, refusal)
	}
	if next, changed, refusal := rules.SetAdmission(control("v1.2.3+10-macos", 10, 4, true), true, now); refusal != nil || changed || next.ControlGeneration != 4 {
		t.Errorf("setting the current value changes nothing: %+v changed=%v refusal=%v", next, changed, refusal)
	}
}

func TestACandidateIsAdmittedOnlyUnderTheControlThatWasCaptured(t *testing.T) {
	t.Parallel()
	four, five := int64(4), int64(5)
	cases := []struct {
		name     string
		control  *rules.Control
		tag      string
		captured *int64
		want     rules.Admission
	}{
		{"no control document is not permission", nil, "v1.2.3+10-macos", nil, rules.AdmissionUnavailable},
		{"a paused control refuses", control("v1.2.3+10-macos", 10, 4, false), "v1.2.3+10-macos", nil, rules.AdmissionDisabled},
		{"the reserved candidate is admitted at capture", control("v1.2.3+10-macos", 10, 4, true), "v1.2.3+10-macos", nil, rules.Admitted},
		{"the reserved candidate is admitted under the captured generation", control("v1.2.3+10-macos", 10, 4, true), "v1.2.3+10-macos", &four, rules.Admitted},
		{"a control changed since capture refuses", control("v1.2.3+10-macos", 10, 5, true), "v1.2.3+10-macos", &four, rules.AdmissionGenerationChanged},
		{"another candidate than the reserved one refuses", control("v1.2.3+11-macos", 11, 5, true), "v1.2.3+10-macos", &five, rules.AdmissionOtherCandidate},
	}
	for _, c := range cases {
		if got := rules.Admit(c.control, c.tag, c.captured); got != c.want {
			t.Errorf("%s: got %d, want %d", c.name, got, c.want)
		}
	}
}

func TestStoredControlIsReadExactlyAndAnUnknownSchemaFailsClosed(t *testing.T) {
	t.Parallel()
	at := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	valid := func() map[string]any {
		return map[string]any{
			"schema_version": int64(1), "promotion_enabled": true, "latest_reserved_tag": "v1.2.3+10-macos",
			"latest_reserved_build_number": int64(10), "control_generation": int64(4), "latest_reserved_at": at,
			"admission_updated_at": at,
		}
	}
	if got, refusal := rules.ReadControl(valid()); refusal != nil || got.ReservedBuild != 10 || got.ControlGeneration != 4 || !got.PromotionEnabled {
		t.Fatalf("valid control: %+v %v", got, refusal)
	}
	cases := map[string]func(map[string]any){
		"an unknown field":                      func(d map[string]any) { d["extra"] = 1 },
		"a missing field":                       func(d map[string]any) { delete(d, "control_generation") },
		"schema version 2":                      func(d map[string]any) { d["schema_version"] = int64(2) },
		"a build that is not the tag's":         func(d map[string]any) { d["latest_reserved_build_number"] = int64(11) },
		"a tag that is not a macOS candidate":   func(d map[string]any) { d["latest_reserved_tag"] = "v1.2.3-windows" },
		"a negative generation":                 func(d map[string]any) { d["control_generation"] = int64(-1) },
		"a timestamp that is not a time":        func(d map[string]any) { d["admission_updated_at"] = "2026-12-01" },
		"no tag but a build":                    func(d map[string]any) { d["latest_reserved_tag"] = nil },
		"enabled that is not a boolean":         func(d map[string]any) { d["promotion_enabled"] = "true" },
		"a reservation time that is not a time": func(d map[string]any) { d["latest_reserved_at"] = nil },
	}
	for name, mutate := range cases {
		doc := valid()
		mutate(doc)
		if _, refusal := rules.ReadControl(doc); refusal == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

func TestPythonTimestampsAreRenderedWithMicrosecondsOnlyWhenPresent(t *testing.T) {
	t.Parallel()
	whole := time.Date(2026, 12, 10, 12, 0, 5, 0, time.UTC)
	if got := rules.PyISOFormat(whole); got != "2026-12-10T12:00:05+00:00" {
		t.Errorf("whole second: %s", got)
	}
	if got := rules.PyISOFormat(whole.Add(123456789 * time.Nanosecond)); got != "2026-12-10T12:00:05.123456+00:00" {
		t.Errorf("fraction: %s", got)
	}
	if got := rules.RFC3339Z(whole.In(time.FixedZone("x", 3600))); got != "2026-12-10T12:00:05Z" {
		t.Errorf("zulu: %s", got)
	}
}

func TestWindowsNoticeAppearsOnlyWhenAnotherChannelWasServed(t *testing.T) {
	t.Parallel()
	if got := rules.WindowsNotice(rules.Beta, rules.Beta); got != "" {
		t.Errorf("same channel: %q", got)
	}
	want := "No beta build is published right now &mdash; serving the latest stable release instead."
	if got := rules.WindowsNotice(rules.Beta, rules.Stable); got != want {
		t.Errorf("fallback: %q", got)
	}
}

func TestPointerMismatchesNameEachFieldThatDisagreesWithTheLegacyRelease(t *testing.T) {
	t.Parallel()
	entry := func(channel rules.Channel, build, zip, dmg string) rules.Entry {
		return rules.Entry{
			Channel: channel, Version: rules.DesktopVersion{Build: build},
			Release: rules.Release{PublishedAt: "2026-12-01T00:00:00Z", Assets: []rules.Asset{{Name: "Omi.zip", URL: zip}, {Name: "omi.dmg", URL: dmg}}},
		}
	}
	pointers := []rules.Entry{entry(rules.Stable, "10", "z1", "d1"), entry(rules.Beta, "12", "z2", "d2")}
	legacy := []rules.Entry{entry(rules.Stable, "11", "z1", "dX")}
	got := rules.PointerMismatches(pointers, legacy)
	want := []rules.Mismatch{{rules.Stable, "build"}, {rules.Stable, "dmg_url"}, {rules.Beta, "missing"}}
	if len(got) != len(want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("got %v, want %v", got, want)
		}
	}
	if len(rules.PointerMismatches(pointers[:1], []rules.Entry{entry(rules.Stable, "10", "z1", "d1")})) != 0 {
		t.Error("an agreeing pointer has no mismatch")
	}
}
