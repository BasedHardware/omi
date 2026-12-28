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
		{"a failed refresh with no last good list serves what it read for a minute, as Python (U1)", rules.FetchFailed, false,
			rules.ListPlan{Serve: rules.ListPartial, LiveTTL: rules.ReleaseListNegativeTTL}},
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
			if fetch == rules.FetchFailed && plan.Serve != rules.ListLastGood && plan.Serve != rules.ListPartial {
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
	if got := rules.WindowsNotice(rules.Beta, rules.Beta, nil); got != "" {
		t.Errorf("same channel: %q", got)
	}
	want := "No beta build is published right now &mdash; serving the latest stable release instead."
	if got := rules.WindowsNotice(rules.Beta, rules.Stable, nil); got != want {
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
