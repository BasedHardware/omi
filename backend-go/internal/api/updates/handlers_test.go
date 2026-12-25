package updates_test

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var firmwarePatterns = map[string]string{
	"latest": "/v2/firmware/latest", "stable": "/v2/firmware/stable", "version": "/v2/firmware/version",
}

func TestFirmwareRoutesAnswerAsThePythonRoutesForEveryRecordedRequest(t *testing.T) {
	v := load(t)
	if len(v.Firmware) < 60 {
		t.Fatalf("only %d recorded firmware requests", len(v.Firmware))
	}
	for _, c := range v.Firmware {
		w := &world{lists: feedLists(updates.FeedFirmware, v.releases(c.Releases))}
		r := request{method: "GET", pattern: firmwarePatterns[c.Route], query: params(c.Params), header: c.Headers}
		if c.Route == "latest" {
			// FastAPI requires these two; the recorded calls go to the route function directly.
			r.query["hardware_revision"], r.query["manufacturer_name"] = []string{"rev"}, []string{"Omi"}
		}
		if c.UID != nil {
			r.uid = *c.UID
		}
		got := w.serve(t, r)
		if got.err != nil || got.status != c.Want.Status || got.detail != c.Want.Detail {
			t.Errorf("%s: got %d %q (%v), Python %d %q", c.Name, got.status, got.detail, got.err, c.Want.Status, c.Want.Detail)
			continue
		}
		if c.Want.Status == 200 && !sameJSON(t, got.body, c.Want.Body) {
			t.Errorf("%s:\n got  %v\n want %v", c.Name, got.body, c.Want.Body)
		}
	}
}

var desktopPatterns = map[string]string{
	"appcast": "/v2/desktop/appcast.xml", "download_latest": "/v2/desktop/download/latest",
	"download_beta": "/v2/desktop/download/beta", "feed": "/v2/desktop/update-feed/windows",
	"download_windows": "/v2/desktop/download/windows",
}

func TestDesktopRoutesAnswerAsThePythonRoutesForEveryRecordedRequest(t *testing.T) {
	v := load(t)
	if len(v.Desktop) < 90 {
		t.Fatalf("only %d recorded desktop requests", len(v.Desktop))
	}
	for _, c := range v.Desktop {
		w := &world{
			lists:    feedLists(updates.FeedDesktop, v.releases(c.Releases)),
			pointers: make(map[rules.Channel]updates.PointerLookup),
		}
		if strings.EqualFold(c.Mode, "legacy") {
			w.mode = updates.PointersLegacy
		}
		for channel, doc := range c.Pointers {
			manifest, refusal := rules.ValidateManifest(document(t, doc))
			if refusal != nil {
				t.Fatalf("%s: pointer manifest refused: %v", c.Name, refusal)
			}
			w.pointers[rules.Channel(channel)] = updates.PointerLookup{
				Found: true, Release: rules.PointerRelease{Manifest: manifest}, Source: rules.SourcePointer,
			}
		}
		got := w.serve(t, request{method: "GET", pattern: desktopPatterns[c.Route], query: params(c.Params)})
		want := c.Want
		ok := got.err == nil && got.status == want.Status && got.detail == want.Detail
		if ok && want.CacheControl != "" {
			ok = got.header["Cache-Control"] == want.CacheControl
		}
		if ok && want.Body != nil {
			ok = sameJSON(t, got.body, want.Body)
		}
		if ok && want.Text != nil {
			ok = got.text == *want.Text
		}
		if ok && (want.Text != nil || want.Digest != nil) {
			ok = got.header["Content-Length"] == strconv.Itoa(len(got.text))
		}
		if ok && want.Digest != nil {
			sum := sha256.Sum256([]byte(got.text))
			ok = hex.EncodeToString(sum[:]) == want.Digest.SHA256 && len(got.text) == want.Digest.Length
		}
		if !ok {
			t.Errorf("%s: got %d %q %v (%v) header %v, Python %d %q %v", c.Name, got.status, got.detail, got.body, got.err,
				got.header, want.Status, want.Detail, want.Body)
		}
		if w.mode == updates.PointersLegacy && w.resolves != 0 {
			t.Errorf("%s: the rollback mode read %d pointers", c.Name, w.resolves)
		}
	}
}

func TestPagesAreServedWithPythonsContentTypes(t *testing.T) {
	v := load(t)
	w := &world{lists: feedLists(updates.FeedDesktop, v.releases(4))}
	appcast := w.serve(t, get("/v2/desktop/appcast.xml"))
	if appcast.status != 200 || appcast.header["Content-Type"] != "application/xml" || appcast.header["Cache-Control"] != "max-age=300" ||
		!strings.HasPrefix(appcast.text, "<?xml") {
		t.Errorf("appcast: %d %v %.40q", appcast.status, appcast.header, appcast.text)
	}
	landing := w.serve(t, get("/v2/desktop/download/latest"))
	if landing.status != 200 || landing.header["Content-Type"] != "text/html; charset=utf-8" || landing.header["Cache-Control"] != "" ||
		!strings.HasPrefix(landing.text, "<!DOCTYPE html>") {
		t.Errorf("landing: %d %v %.40q", landing.status, landing.header, landing.text)
	}
}

// listRoutes are the requests whose answer comes from a release list.
func listRoutes() []request {
	return []request{
		get("/v2/firmware/latest", "device_model", "Omi CV 1", "firmware_revision", "3.0.10", "hardware_revision", "r", "manufacturer_name", "Omi"),
		get("/v2/firmware/stable", "device_model", "Omi CV 1"),
		get("/v2/firmware/version", "device_model", "Omi CV 1", "version", "3.0.16"),
		get("/v2/desktop/appcast.xml"),
		get("/v2/desktop/appcast.xml", "identity", "beta"),
		get("/v2/desktop/appcast.xml", "platform", "windows"),
		get("/v2/desktop/download/latest"),
		get("/v2/desktop/download/latest", "channel", "beta"),
		get("/v2/desktop/download/beta"),
		get("/v2/desktop/update-feed/windows"),
		get("/v2/desktop/update-feed/windows", "channel", "beta"),
		get("/v2/desktop/download/windows"),
	}
}

// A refresh that fails with no last good list reaches the routes as the list it read, possibly
// empty (updatesstore ListPartial), so these are also its answers (U1, as Python).
func TestWhenTheReleaseListIsEmptyTheAnswerIsPythonsNothing(t *testing.T) {
	want := map[string]struct {
		status int
		reason apix.Reason
	}{
		"/v2/firmware/latest":             {404, updates.ReasonNoReleases},
		"/v2/firmware/stable":             {404, updates.ReasonNoReleases},
		"/v2/firmware/version":            {404, updates.ReasonNoReleases},
		"/v2/desktop/appcast.xml":         {404, updates.ReasonNoLiveRelease},
		"/v2/desktop/download/latest":     {404, updates.ReasonNoLiveRelease},
		"/v2/desktop/download/beta":       {404, updates.ReasonNoLiveRelease},
		"/v2/desktop/update-feed/windows": {404, updates.ReasonNoFeed},
		"/v2/desktop/download/windows":    {404, updates.ReasonNoLiveRelease},
	}
	for _, r := range listRoutes() {
		got := (&world{}).serve(t, r)
		if got.status != want[r.pattern].status || got.reason != want[r.pattern].reason {
			t.Errorf("%s %v: got %d reason %q, want %d %q", r.pattern, r.query, got.status, got.reason,
				want[r.pattern].status, want[r.pattern].reason)
		}
	}
}

func pointerWorld(t *testing.T, channels ...rules.Channel) *world {
	t.Helper()
	v := load(t)
	w := &world{pointers: make(map[rules.Channel]updates.PointerLookup)}
	for _, c := range v.Desktop {
		for channel, doc := range c.Pointers {
			for _, wanted := range channels {
				if rules.Channel(channel) != wanted {
					continue
				}
				manifest, refusal := rules.ValidateManifest(document(t, doc))
				if refusal != nil {
					t.Fatal(refusal)
				}
				w.pointers[wanted] = updates.PointerLookup{
					Found: true, Release: rules.PointerRelease{Manifest: manifest}, Source: rules.SourcePointerCache,
				}
			}
		}
	}
	if len(w.pointers) != len(channels) {
		t.Fatalf("the vectors hold pointers for %d of %v", len(w.pointers), channels)
	}
	return w
}

func TestAChannelServedFromItsPointerIsAnsweredWhileGitHubIsDownAndTheOtherAnswersFromWhatWasRead(t *testing.T) {
	w := pointerWorld(t, rules.Stable)
	// GitHub is down with no last good list: the store serves what it read, here nothing.
	stable := w.serve(t, get("/v2/desktop/appcast.xml", "identity", "stable"))
	if stable.status != 200 || !strings.Contains(stable.text, "<item>") {
		t.Errorf("stable identity with a stable pointer: %d %q %.80q", stable.status, stable.detail, stable.text)
	}
	if got := w.serve(t, get("/v2/desktop/download/latest", "channel", "stable")); got.status != 200 {
		t.Errorf("stable download with a stable pointer: %d %q", got.status, got.detail)
	}
	// The beta channel has no pointer: it answers as Python does from an empty legacy list,
	// never 503 (U1).
	for _, r := range []request{
		get("/v2/desktop/appcast.xml", "identity", "beta"),
		get("/v2/desktop/download/latest", "channel", "beta"),
		get("/v2/desktop/download/beta"),
	} {
		if got := w.serve(t, r); got.status >= 500 {
			t.Errorf("%s %v: got %d %q reason %q, want Python's answer for an empty list", r.pattern, r.query, got.status, got.detail, got.reason)
		}
	}
}

func TestWhenBothChannelsHaveAPointerTheStableFeedReadsNoReleaseList(t *testing.T) {
	w := pointerWorld(t, rules.Stable, rules.Beta)
	got := w.serve(t, get("/v2/desktop/appcast.xml"))
	if got.status != 200 || w.loads[updates.FeedDesktop] != 0 || w.resolves != 2 {
		t.Errorf("status %d, %d release-list loads, %d pointer reads; want 200, 0, 2", got.status, w.loads[updates.FeedDesktop], w.resolves)
	}
}

func TestOnlyMacOSReadsPointers(t *testing.T) {
	for _, r := range []request{
		get("/v2/desktop/update-feed/windows"), get("/v2/desktop/download/windows"),
		get("/v2/desktop/appcast.xml", "platform", "windows"), get("/v2/desktop/appcast.xml", "platform", "linux"),
		get("/v2/desktop/download/latest", "platform", "linux"),
	} {
		w := pointerWorld(t, rules.Stable, rules.Beta)
		w.serve(t, r)
		if w.resolves != 0 || w.loads[updates.FeedDesktop] != 1 {
			t.Errorf("%s %v: %d pointer reads, %d list loads; want 0 and 1", r.pattern, r.query, w.resolves, w.loads[updates.FeedDesktop])
		}
	}
}

func TestOneRequestLoadsAReleaseListAtMostOnce(t *testing.T) {
	v := load(t)
	for set := range v.ReleaseSets {
		for _, r := range listRoutes() {
			w := &world{lists: map[updates.Feed][]rules.Release{
				updates.FeedDesktop: v.releases(set), updates.FeedFirmware: v.releases(set),
			}}
			w.serve(t, r)
			if w.loads[updates.FeedDesktop]+w.loads[updates.FeedFirmware] > 1 {
				t.Errorf("set %d %s %v: %d list loads", set, r.pattern, r.query, w.loads[updates.FeedDesktop]+w.loads[updates.FeedFirmware])
			}
		}
	}
}

func TestARequestThatEndedIsLeftToTheShellNotAnsweredAsUnavailable(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	for _, r := range listRoutes() {
		w := &world{listErr: context.Canceled}
		got := serveOn(ctx, t, w.unit(t), r)
		if !errors.Is(got.err, context.Canceled) {
			t.Errorf("%s: got %d %q err %v; want the request's own error", r.pattern, got.status, got.detail, got.err)
		}
	}
}

func TestARequestMissingARequiredParameterIsRefusedBeforeAnythingIsRead(t *testing.T) {
	w := &world{}
	got := w.serve(t, get("/v2/firmware/latest", "firmware_revision", "1.0.0"))
	if got.status != 422 || got.reason != apix.ReasonInvalidRequest || len(got.issues) != 3 {
		t.Fatalf("got %d %q %v", got.status, got.reason, got.issues)
	}
	for i, name := range []string{"device_model", "hardware_revision", "manufacturer_name"} {
		issue := got.issues[i]
		if issue.Type != "missing" || len(issue.Loc) != 2 || issue.Loc[0] != "query" || issue.Loc[1] != name || issue.Input != nil {
			t.Errorf("issue %d = %+v, want missing query %s", i, issue, name)
		}
	}
	for _, r := range []request{get("/v2/firmware/stable"), get("/v2/firmware/version", "device_model", "Omi CV 1")} {
		if got := w.serve(t, r); got.status != 422 || len(got.issues) != 1 || got.issues[0].Type != "missing" {
			t.Errorf("%s: got %d %v", r.pattern, got.status, got.issues)
		}
	}
	if len(w.loads) != 0 {
		t.Errorf("a refused request loaded %v", w.loads)
	}
}

// The pattern is visible twice in FastAPI's response. Preserve the Python wire
// answer, including the ordering of the allowed values.
func TestInvalidDesktopChannelMatchesPython(t *testing.T) {
	const recorded = `{"detail":[{"type":"string_pattern_mismatch","loc":["query","channel"],"msg":"String should match pattern '^(beta|stable)$'","input":"BETA","ctx":{"pattern":"^(beta|stable)$"}}]}`
	var want any
	if err := json.Unmarshal([]byte(recorded), &want); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/v2/desktop/download/latest", "/v2/desktop/update-feed/windows"} {
		got := (&world{}).serve(t, get(path, "channel", "BETA"))
		if got.status != 422 || !sameJSON(t, got.body, want) {
			t.Errorf("%s: got %d %v, want Python response %s", path, got.status, got.body, recorded)
		}
	}
}

func TestAParameterOutsideItsSetIsRefusedAndTheLastValueWins(t *testing.T) {
	w := &world{}
	for _, r := range []request{
		get("/v2/desktop/appcast.xml", "platform", "ios"),
		get("/v2/desktop/appcast.xml", "identity", "nightly"),
		get("/v2/desktop/appcast.xml", "platform", "macos", "platform", "MacOS"),
		get("/v2/desktop/download/latest", "channel", "alpha"),
		get("/v2/desktop/download/latest", "identity", ""),
		get("/v2/desktop/download/beta", "platform", "mac"),
		get("/v2/desktop/update-feed/windows", "channel", "stable "),
		get("/v2/desktop/download/windows", "channel", "\nbeta"),
		get("/v2/desktop/update-policy", "platform", "android"),
	} {
		got := w.serve(t, r)
		if got.status != 422 || len(got.issues) != 1 || got.issues[0].Type != "string_pattern_mismatch" || got.issues[0].Loc[0] != "query" {
			t.Errorf("%s %v: got %d %v", r.pattern, r.query, got.status, got.issues)
		}
	}
	if len(w.loads) != 0 || w.resolves != 0 {
		t.Errorf("a refused request read something: %v, %d", w.loads, w.resolves)
	}
	// A repeated parameter: the last value is the one used.
	if got := w.serve(t, get("/v2/desktop/appcast.xml", "platform", "ios", "platform", "windows")); got.status != 404 ||
		got.detail != "No desktop releases found for platform: windows" {
		t.Errorf("repeated platform: %d %q", got.status, got.detail)
	}
}

func TestAValueWithAFinalNewlineIsOutsideTheSetAndRefused(t *testing.T) {
	v := load(t)
	w := &world{lists: feedLists(updates.FeedDesktop, v.releases(4))}
	for _, r := range []request{
		get("/v2/desktop/appcast.xml", "platform", "macos\n"),
		get("/v2/desktop/appcast.xml", "identity", "beta\n"),
		get("/v2/desktop/download/latest", "channel", "stable\n"),
		get("/v2/desktop/download/latest", "identity", "beta\n"),
		get("/v2/desktop/update-feed/windows", "channel", "beta\n"),
		get("/v2/desktop/update-policy", "platform", "linux\n"),
	} {
		got := w.serve(t, r)
		if got.status != 422 || len(got.issues) != 1 || got.issues[0].Type != "string_pattern_mismatch" {
			t.Errorf("%s %q: got %d %v, want 422", r.pattern, r.query, got.status, got.issues)
		}
	}
	if len(w.loads) != 0 {
		t.Errorf("a refused request loaded %v", w.loads)
	}
}

func TestPreviewRoutesServeTheLandingPageOrNotFound(t *testing.T) {
	v := load(t)
	identity := func(slug string) string { return rules.PreviewIdentity(sha256.Sum256([]byte(slug))) }
	manifest, refusal := rules.NormalizePreview(document(t, v.Previews.Cases[0].Doc), identity)
	if refusal != nil || v.Previews.Cases[0].Want.Landing == nil {
		t.Fatalf("the first recorded preview is not the valid one: %v", refusal)
	}
	sha := manifest.SourceSHA
	w := &world{previews: map[string]rules.PreviewManifest{manifest.Slug: manifest, manifest.Slug + "/" + sha: manifest}}
	current := request{method: "GET", pattern: "/v2/desktop/previews/{slug}", path: map[string]string{"slug": manifest.Slug}}
	immutable := request{
		method: "GET", pattern: "/v2/desktop/previews/{slug}/{source_sha}",
		path: map[string]string{"slug": manifest.Slug, "source_sha": sha},
	}
	for _, r := range []request{current, immutable} {
		got := w.serve(t, r)
		if got.status != 200 || got.text != *v.Previews.Cases[0].Want.Landing || got.header["Cache-Control"] != "no-store" ||
			got.header["Content-Type"] != "text/html; charset=utf-8" {
			t.Errorf("%s: %d %v, page equals Python's: %v", r.pattern, got.status, got.header, got.text == *v.Previews.Cases[0].Want.Landing)
		}
	}
	asked := len(w.previewAsk)
	for name, r := range map[string]request{
		"unknown slug":     {method: "GET", pattern: current.pattern, path: map[string]string{"slug": "other"}},
		"unknown artifact": {method: "GET", pattern: immutable.pattern, path: map[string]string{"slug": manifest.Slug, "source_sha": strings.Repeat("0", 40)}},
	} {
		if got := w.serve(t, r); got.status != 404 || got.detail != "Preview not found" || got.reason != updates.ReasonPreviewNotFound {
			t.Errorf("%s: %d %q %q", name, got.status, got.detail, got.reason)
		}
	}
	if len(w.previewAsk) != asked+2 {
		t.Errorf("the store was asked %d times for two well-formed names", len(w.previewAsk)-asked)
	}
	// A name that is not well formed names nothing, and the store is not asked.
	for name, r := range map[string]request{
		"slug with a slash":  {method: "GET", pattern: current.pattern, path: map[string]string{"slug": "a/b"}},
		"upper-case slug":    {method: "GET", pattern: current.pattern, path: map[string]string{"slug": "New-Onboarding"}},
		"short source sha":   {method: "GET", pattern: immutable.pattern, path: map[string]string{"slug": manifest.Slug, "source_sha": "abab"}},
		"bad slug, good sha": {method: "GET", pattern: immutable.pattern, path: map[string]string{"slug": "", "source_sha": sha}},
	} {
		if got := w.serve(t, r); got.status != 404 || got.detail != "Preview not found" {
			t.Errorf("%s: %d %q", name, got.status, got.detail)
		}
	}
	if len(w.previewAsk) != asked+2 {
		t.Errorf("the store was asked for a malformed name: %v", w.previewAsk[asked+2:])
	}
	// A digest is matched without regard to case, as Python lower-cases it before the read.
	upper := immutable
	upper.path = map[string]string{"slug": manifest.Slug, "source_sha": strings.ToUpper(sha)}
	if got := w.serve(t, upper); got.status != 200 || w.previewAsk[len(w.previewAsk)-1] != manifest.Slug+"/"+sha {
		t.Errorf("upper-case digest: %d, store asked for %q", got.status, w.previewAsk[len(w.previewAsk)-1])
	}
	w.previewErr = errors.New("store down")
	if got := w.serve(t, current); got.status != 500 || got.reason != updates.ReasonStoreUnavailable {
		t.Errorf("store failure: %d %q", got.status, got.reason)
	}
}

func TestUpdatePolicyRouteAnswersAsPythonForEveryRecordedDocumentPlatformAndBuild(t *testing.T) {
	v := load(t)
	if len(v.Policies) < 200 {
		t.Fatalf("only %d recorded policies", len(v.Policies))
	}
	for _, c := range v.Policies {
		doc := document(t, v.PolicyDocs[c.Doc])
		w := &world{policyDoc: doc, policyExists: doc != nil}
		r := get("/v2/desktop/update-policy", "platform", c.Platform)
		if c.CurrentBuild != nil {
			r.query["current_build"] = []string{strconv.FormatInt(*c.CurrentBuild, 10)}
		}
		got := w.serve(t, r)
		if got.status != 200 || !sameJSON(t, got.body, c.Want) {
			t.Errorf("%s %s:\n got  %d %v\n want %v", c.Name, c.Platform, got.status, got.body, c.Want)
		}
	}
}

func TestPolicyBuildAcceptsPydanticIntegers(t *testing.T) {
	w := &world{}
	for _, raw := range []string{"12.0", "1_2", " 1_2.00 "} {
		if got := w.serve(t, get("/v2/desktop/update-policy", "current_build", raw)); got.status != 200 {
			t.Errorf("current_build=%q: %d %v", raw, got.status, got.issues)
		}
	}
}

func TestAnUnreadablePolicyIsTheDefaultPolicyAndTheNoticeStillOverlaysIt(t *testing.T) {
	w := &world{policyErr: errors.New("store down"), policyDoc: map[string]any{"active": true}, policyExists: true}
	got := w.serve(t, get("/v2/desktop/update-policy"))
	if got.status != 200 || !sameJSON(t, got.body, policyBody(rules.DefaultPolicy())) {
		t.Errorf("unreadable policy: %d %v", got.status, got.body)
	}
	notice := rules.DefaultNotice()
	notice.ShowUntil = now.Add(1)
	w.notice = &notice
	overlaid := w.serve(t, get("/v2/desktop/update-policy"))
	want := rules.OverlayNotice(rules.DefaultPolicy(), rules.MacOS, &notice, now)
	if !sameJSON(t, overlaid.body, policyBody(want)) || sameJSON(t, overlaid.body, got.body) {
		t.Errorf("notice overlay on macOS: %v", overlaid.body)
	}
	if other := w.serve(t, get("/v2/desktop/update-policy", "platform", "windows")); !sameJSON(t, other.body, got.body) {
		t.Errorf("the macOS notice changed the windows policy: %v", other.body)
	}
	for _, bad := range []string{"-1", "abc", "", "1.5"} {
		if refused := w.serve(t, get("/v2/desktop/update-policy", "current_build", bad)); refused.status != 422 || len(refused.issues) != 1 {
			t.Errorf("current_build=%q: %d %v", bad, refused.status, refused.issues)
		}
	}
}

func policyBody(p rules.Policy) map[string]any {
	optional := func(text rules.Text) any {
		if !text.Set {
			return nil
		}
		return text.Value
	}
	build := func(n *int64) any {
		if n == nil {
			return nil
		}
		return *n
	}
	var platforms any
	if p.HasPlatforms {
		platforms = append([]string{}, p.Platforms...)
	}
	return map[string]any{
		"id": p.ID, "active": p.Active, "severity": p.Severity, "maximum_build_number": build(p.MaximumBuild),
		"latest_build_number": build(p.LatestBuild), "title": optional(p.Title), "message": optional(p.Message),
		"cta_text": p.CTAText, "download_url": p.DownloadURL, "can_dismiss": p.CanDismiss, "platforms": platforms,
	}
}

func TestMacBetaLegacyRequiresAnAbsentPointer(t *testing.T) {
	lists := feedLists(updates.FeedDesktop, load(t).releases(4))
	absent := &world{lists: lists}
	blocked := &world{lists: lists, pointers: map[rules.Channel]updates.PointerLookup{
		rules.Beta: {Miss: rules.MissInvalid}, rules.Stable: {Miss: rules.MissInvalid},
	}}
	for _, tc := range []struct {
		r     request
		asset string
	}{
		{get("/v2/desktop/appcast.xml", "identity", "beta"), "Omi.Beta.zip"},
		{get("/v2/desktop/download/latest", "channel", "beta"), "omi-beta.dmg"},
		{get("/v2/desktop/download/beta"), "omi-beta.dmg"},
	} {
		if got := absent.serve(t, tc.r); got.status != 200 || !strings.Contains(got.text, tc.asset) {
			t.Fatalf("%s missing legacy release", tc.r.pattern)
		}
		if got := blocked.serve(t, tc.r); got.status >= 500 || strings.Contains(got.text, tc.asset) || strings.Contains(got.text, "<item>") {
			t.Errorf("%s offered legacy Beta", tc.r.pattern)
		}
	}
	for _, r := range []request{get("/v2/desktop/appcast.xml"), get("/v2/desktop/download/latest")} {
		want, got := absent.serve(t, r), blocked.serve(t, r)
		if got.status != 200 || got.text != want.text {
			t.Errorf("%s changed Stable", r.pattern)
		}
	}
}
