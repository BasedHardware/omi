package updates_test

import (
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

const bridgeTag = "v0.12.600+12600-macos"

func bridgeRelease(tag, date, channel, name string) rules.Release {
	return rules.Release{
		Tag: tag, PublishedAt: date,
		Body: "<!-- KEY_VALUE_START\nisLive: true\nchannel: " + channel + "\nedSignature: " + name + "-sig\nbetaEdSignature: " +
			name + "-beta-sig\nKEY_VALUE_END -->",
		Assets: []rules.Asset{
			{Name: "Omi.zip", URL: "https://example.com/" + name + "/Omi.zip"},
			{Name: "Omi.Beta.zip", URL: "https://example.com/" + name + "/Omi.Beta.zip"},
		},
	}
}

func bridgeWorld(t *testing.T) *world {
	t.Helper()
	bridge, ok := rules.ParseSparkleBridge("12600", bridgeTag)
	if !ok {
		t.Fatal("the bridge was refused")
	}
	return &world{bridge: bridge, lists: feedLists(updates.FeedDesktop, []rules.Release{
		bridgeRelease("v0.12.620+12620-macos", "2027-01-03T00:00:00Z", "stable", "latest"),
		bridgeRelease("v0.12.621+12621-macos", "2027-01-04T00:00:00Z", "beta", "latest"),
		bridgeRelease(bridgeTag, "2027-01-01T00:00:00Z", "stable", "bridge"),
	})}
}

func appcastFor(t *testing.T, w *world, userAgent string, params ...string) string {
	t.Helper()
	r := get("/v2/desktop/appcast.xml", params...)
	r.header = map[string]string{"User-Agent": userAgent}
	got := w.serve(t, r)
	if got.status != 200 || got.header["Cache-Control"] != "max-age=300" {
		t.Fatalf("%q %v: %d %v", userAgent, params, got.status, got.header)
	}
	return got.text
}

func TestOnlyAMacAppOlderThanTheBridgeIsOfferedIt(t *testing.T) {
	for _, c := range []struct {
		name, userAgent, identity, want string
	}{
		{"old stable", "Omi/0.12.585 Sparkle/2.9.4", "stable", "bridge/Omi.zip bridge-sig"},
		{"old beta", "Omi Beta/0.12.599 Sparkle/2.9.4", "beta", "bridge/Omi.Beta.zip bridge-beta-sig"},
		{"old bare build", "Omi/12599 Sparkle/2.9.4", "stable", "bridge/Omi.zip bridge-sig"},
		{"on the bridge", "Omi/0.12.600 Sparkle/2.9.4", "stable", "latest/Omi.zip latest-sig"},
		{"beta on the bridge", "Omi Beta/0.12.600 Sparkle/2.9.4", "beta", "latest/Omi.Beta.zip latest-beta-sig"},
		{"past the bridge", "Omi/0.12.601 Sparkle/2.9.4", "stable", "latest/Omi.zip latest-sig"},
		{"a later major", "Omi/1.0.0 Sparkle/2.9.4", "stable", "latest/Omi.zip latest-sig"},
		{"no user agent", "", "stable", "latest/Omi.zip latest-sig"},
		{"not Sparkle", "curl/8.7.1", "stable", "latest/Omi.zip latest-sig"},
		{"no version", "Omi/? Sparkle/2.9.4", "stable", "latest/Omi.zip latest-sig"},
	} {
		w := bridgeWorld(t)
		text := appcastFor(t, w, c.userAgent, "identity", c.identity)
		url, signature, _ := strings.Cut(c.want, " ")
		if strings.Count(text, "<item>") != 1 || !strings.Contains(text, "https://example.com/"+url+`"`) ||
			!strings.Contains(text, `sparkle:edSignature="`+signature+`"`) || len(w.bridgeMisses) != 0 {
			t.Errorf("%s: want %s, got %s (misses %v)", c.name, c.want, text, w.bridgeMisses)
		}
		if strings.HasPrefix(url, "bridge") && (!strings.Contains(text, "<sparkle:version>12600<") ||
			!strings.Contains(text, "<sparkle:shortVersionString>0.12.600<")) {
			t.Errorf("%s: %s", c.name, text)
		}
	}
}

func TestAChannelNotYetPastTheBridgeServesItsOwnLatest(t *testing.T) {
	bridge := bridgeRelease(bridgeTag, "2027-01-01T00:00:00Z", "beta", "bridge")
	for _, c := range []struct{ latest, identity, want string }{
		{"v0.12.590+12590-macos", "stable", "latest-sig"},
		{"v0.12.590+12590-macos", "beta", "bridge-beta-sig"},
		{"v0.12.601+12601-macos", "stable", "bridge-sig"},
	} {
		w := bridgeWorld(t)
		w.lists[updates.FeedDesktop] = []rules.Release{
			bridgeRelease(c.latest, "2026-12-30T00:00:00Z", "stable", "latest"),
			bridgeRelease("v0.12.621+12621-macos", "2027-01-04T00:00:00Z", "beta", "latest"),
			bridge,
		}
		text := appcastFor(t, w, "Omi/0.12.585 Sparkle/2.9.4", "identity", c.identity)
		if !strings.Contains(text, `"`+c.want+`"`) || len(w.bridgeMisses) != 0 {
			t.Errorf("stable at %s, %s: misses %v, %s", c.latest, c.identity, w.bridgeMisses, text)
		}
	}

	// Equal to the bridge: the channel's own entry is served, without looking the bridge up.
	w := bridgeWorld(t)
	w.lists[updates.FeedDesktop] = []rules.Release{bridgeRelease(bridgeTag, "2027-01-01T00:00:00Z", "stable", "latest")}
	latest := rules.AppcastItems(rules.LegacyEntries(w.lists[updates.FeedDesktop], rules.MacOS), rules.Stable, nil)
	if len(latest) != 1 || w.bridge.Offers(rules.MacOS, "Omi/0.12.585 Sparkle/2.9.4", latest) {
		t.Errorf("a channel on the bridge itself offered it: %v", latest)
	}
}

func TestWithoutABridgeOrOffMacOSTheUserAgentChangesNothing(t *testing.T) {
	const old = "Omi/0.12.585 Sparkle/2.9.4"
	off := bridgeWorld(t)
	off.bridge = rules.SparkleBridge{}
	if text := appcastFor(t, off, old); text != appcastFor(t, off, "") || !strings.Contains(text, "latest-sig") {
		t.Errorf("no bridge: %s", text)
	}
	for _, platform := range []string{"windows", "linux"} {
		w := bridgeWorld(t)
		w.lists[updates.FeedDesktop] = append(w.lists[updates.FeedDesktop],
			bridgeRelease("v0.12.500+12500-"+platform, "2027-01-02T00:00:00Z", "stable", platform))
		if text := appcastFor(t, w, old, "platform", platform); !strings.Contains(text, platform+"-sig") {
			t.Errorf("%s: %s", platform, text)
		}
	}
}

func TestABridgeThatCannotBeServedIsReportedAndTheLatestIsServed(t *testing.T) {
	for name, spoil := range map[string]func([]rules.Release) []rules.Release{
		"missing":   func(l []rules.Release) []rules.Release { return l[:2] },
		"draft":     func(l []rules.Release) []rules.Release { l[2].Draft = true; return l },
		"unsigned":  func(l []rules.Release) []rules.Release { l[2].Body = ""; return l },
		"no assets": func(l []rules.Release) []rules.Release { l[2].Assets = nil; return l },
	} {
		for _, identity := range []string{"stable", "beta"} {
			w := bridgeWorld(t)
			w.lists[updates.FeedDesktop] = spoil(w.lists[updates.FeedDesktop])
			text := appcastFor(t, w, "Omi/0.12.585 Sparkle/2.9.4", "identity", identity)
			if !strings.Contains(text, "/latest/") || !slices.Equal(w.bridgeMisses, []string{bridgeTag}) {
				t.Errorf("%s %s: misses %v, %s", name, identity, w.bridgeMisses, text)
			}
		}
	}
}

func TestABridgeTheListNoLongerReachesIsFoundByItsTag(t *testing.T) {
	w := bridgeWorld(t)
	list := w.lists[updates.FeedDesktop]
	w.lists[updates.FeedDesktop], w.byTag = list[:2], map[string]rules.Release{bridgeTag: list[2]}
	for identity, signature := range map[string]string{"stable": "bridge-sig", "beta": "bridge-beta-sig"} {
		text := appcastFor(t, w, "Omi/0.12.585 Sparkle/2.9.4", "identity", identity)
		if !strings.Contains(text, `"`+signature+`"`) || len(w.bridgeMisses) != 0 {
			t.Errorf("%s: misses %v, %s", identity, w.bridgeMisses, text)
		}
	}
}

func TestABridgeMustNameOneMacRelease(t *testing.T) {
	if bridge, ok := rules.ParseSparkleBridge("", ""); !ok || bridge != (rules.SparkleBridge{}) {
		t.Errorf("unset: %v %t", bridge, ok)
	}
	for _, c := range [][2]string{
		{"12600", ""}, {"", bridgeTag}, {"12601", bridgeTag}, {"x", bridgeTag},
		{"12600", "v0.12.600+12600-windows"}, {"12600", "main"},
	} {
		if bridge, ok := rules.ParseSparkleBridge(c[0], c[1]); ok || bridge != (rules.SparkleBridge{}) {
			t.Errorf("%v was accepted: %v", c, bridge)
		}
	}
}
