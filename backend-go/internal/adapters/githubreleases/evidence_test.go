package githubreleases

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	testTag    = "v0.11.300+11300-macos"
	testSource = "abababababababababababababababababababab"
	testRoot   = "/BasedHardware/omi/releases/download/" + testTag + "/"
)

func fixtureSmoke(t *testing.T, beta bool, goodCallback bool, zipDigest, dmgDigest string) []byte {
	t.Helper()
	bundle := "com.omi.computer-macos"
	checks := []string{
		"Launch + identity metadata is aligned",
		"Auth persistence prerequisites: signing identity and Keychain-compatible entitlements are sane",
		"Backend routing config matches the declared external backend",
		"Sparkle/update metadata and authoritative ZIP artifacts are present",
		"Native helper/runtime bundle integrity passed",
		"Local storage/database package surface is present",
		"Signed desktop artifact smoke completed",
	}
	if beta {
		bundle += ".beta"
		checks = append(checks,
			"Signed app launches and remains alive",
			"Signed artifact Keychain write/read/delete canary passed",
			"Signed app relaunched for UserNotifications callback canary",
			"UserNotifications settings callback completion canary passed",
		)
	}
	proof := map[string]any{
		"ok": true, "release_tag": testTag, "expected_channel": "beta", "bundle_id": bundle,
		"version": "0.11.300", "build": "11300", "team_id": "9536L8KLMP", "source_sha": testSource, "checks": checks,
		"artifacts": []map[string]string{{"label": "sparkle_zip", "sha256": zipDigest}, {"label": "dmg", "sha256": dmgDigest}},
		"notification_callback_canary": map[string]any{
			"schema": 1, "event": "user-notifications-settings-callback-completed", "bundle_id": bundle,
			"main_actor": true, "validated": goodCallback, "authorization_status": 1,
		},
	}
	raw, err := json.Marshal(proof)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func sumHex(data []byte) string { return fmt.Sprintf("%x", sha256.Sum256(data)) }

func TestBetaEvidenceBindsTheReleaseBothIdentitiesAndTheirArtifacts(t *testing.T) {
	for _, tc := range []struct {
		name, relation      string
		callback, emergency bool
		corrupt             string
		wantTier            string
	}{
		{name: "normal", relation: "ahead", callback: true, wantTier: "signed-smoke"},
		{name: "wrong callback", relation: "ahead"},
		{name: "wrong bytes", relation: "ahead", callback: true, corrupt: "desktop-smoke-result-beta.json"},
		{name: "unmerged commit", relation: "behind", callback: true},
		{name: "emergency", relation: "identical", emergency: true, wantTier: "emergency"},
		{name: "emergency wrong installer", relation: "identical", emergency: true, corrupt: "omi.dmg"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			payloads := map[string][]byte{
				"Omi.zip": []byte("stable zip"), "omi.dmg": []byte("stable dmg"),
				"Omi.Beta.zip": []byte("beta zip"), "omi-beta.dmg": []byte("beta dmg"),
			}
			payloads["desktop-smoke-result.json"] = fixtureSmoke(t, false, false, sumHex(payloads["Omi.zip"]), sumHex(payloads["omi.dmg"]))
			payloads["desktop-smoke-result-beta.json"] = fixtureSmoke(t, true, tc.callback, sumHex(payloads["Omi.Beta.zip"]), sumHex(payloads["omi-beta.dmg"]))
			var assets []rules.CandidateAsset
			for name, data := range payloads {
				assets = append(assets, rules.CandidateAsset{Name: name, URL: "https://github.com" + testRoot + name, Digest: "sha256:" + sumHex(data)})
			}
			absent := false
			release := rules.CandidateRelease{
				Tag: testTag, Draft: &absent, Prerelease: &absent, PublishedAt: "2026-12-12T00:00:00Z", Assets: assets,
				Body: "<!-- KEY_VALUE_START\nchannel: candidate\nisLive: false\nedSignature: stable==\nbetaEdSignature: beta==\nKEY_VALUE_END -->",
			}
			source := map[string]any{"object": map[string]string{"type": "commit", "sha": testSource}}
			api := "/repos/BasedHardware/omi/"
			provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body any
				switch r.URL.Path {
				case api + "releases/tags/" + testTag:
					body = release
				case api + "git/ref/tags/" + testTag:
					body = source
				case api + "compare/" + testSource + "...main":
					body = map[string]string{"status": tc.relation}
				default:
					name, ok := strings.CutPrefix(r.URL.Path, testRoot)
					data := payloads[name]
					if !ok || data == nil {
						http.NotFound(w, r)
						return
					}
					if name == tc.corrupt {
						data = []byte("mismatched bytes")
					}
					if _, writeErr := w.Write(data); writeErr != nil {
						t.Error(writeErr)
					}
					return
				}
				if encodeErr := json.NewEncoder(w).Encode(body); encodeErr != nil {
					t.Error(encodeErr)
				}
			}))
			t.Cleanup(provider.Close)
			c := clock.Fixed{T: time.Date(2026, 12, 13, 0, 0, 0, 0, time.UTC)}
			client, err := New(Config{Base: provider.URL, Token: "fixture"}, safehttp.NewBreakers(c), c)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(client.Close)
			evidence, err := NewEvidence(client, provider.URL, c, 7*24*time.Hour)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(evidence.Close)
			verify := evidence.Signed
			if tc.emergency {
				verify = evidence.Emergency
			}
			m, err := verify(t.Context(), apitest.CallForTest(t, ""), testTag)
			if tc.wantTier == "" {
				if err == nil {
					t.Fatal("admitted an unverified candidate")
				}
				return
			}
			if err != nil || m.ReleaseID() != testTag || m.Tier() != tc.wantTier || m.Passed() ||
				m.Fields()["app_source_sha"] != testSource {
				t.Fatalf("candidate manifest: %v, %v", m.Fields(), err)
			}
		})
	}
}

type transportFunc func(*http.Request) (*http.Response, error)

func (f transportFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestAssetRedirectCarriesNoCredentialsAndStaysOnTheExactCDNHost(t *testing.T) {
	for _, tc := range []struct {
		location, payload string
		secondRedirect    bool
		want              bool
	}{
		{location: "https://release-assets.githubusercontent.com/file", payload: "smoke", want: true},
		{location: "https://release-assets.githubusercontent.com/file", payload: strings.Repeat("x", maxSmokeBytes+1)},
		{location: "https://release-assets.githubusercontent.com/file", secondRedirect: true},
		{location: "http://release-assets.githubusercontent.com/file"},
		{location: "https://release-assets.githubusercontent.com:443/file"},
		{location: "https://user@release-assets.githubusercontent.com/file"},
		{location: "https://different.example/file"},
	} {
		t.Run(tc.location+fmt.Sprint(len(tc.payload), tc.secondRedirect), func(t *testing.T) {
			assets := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if strings.HasPrefix(r.URL.Path, testRoot) {
					if r.Header.Get("Authorization") != "Bearer fixture" {
						t.Error("first hop missed its configured credential")
					}
					w.Header().Set("Location", tc.location)
					w.WriteHeader(http.StatusFound)
					return
				}
				if r.URL.Path != "/file" || r.Header.Get("Authorization") != "" || r.Header.Get("Referer") != "" {
					t.Errorf("unexpected redirected request to %s", r.URL.Path)
				}
				if tc.secondRedirect {
					w.Header().Set("Location", "https://release-assets.githubusercontent.com/third")
					w.WriteHeader(http.StatusFound)
					return
				}
				if _, err := w.Write([]byte(tc.payload)); err != nil {
					t.Error(err)
				}
			}))
			t.Cleanup(assets.Close)
			c := clock.Fixed{}
			api, err := New(Config{Base: assets.URL, Token: "fixture"}, safehttp.NewBreakers(c), c)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(api.Close)
			evidence, err := NewEvidence(api, assets.URL, c, time.Hour)
			if err != nil {
				t.Fatal(err)
			}
			target, err := url.Parse(assets.URL)
			if err != nil {
				t.Fatal(err)
			}
			original := evidence.assets.Transport
			evidence.assets.Transport = transportFunc(func(r *http.Request) (*http.Response, error) {
				if r.URL.Host == target.Host {
					return original.RoundTrip(r)
				}
				if r.URL.Scheme != "https" || r.URL.Host != assetHost || r.URL.User != nil || r.URL.Path != "/file" {
					t.Errorf("followed refused URL %s", r.URL)
					return nil, rules.ErrCandidateEvidence
				}
				request := r.Clone(r.Context())
				request.URL.Scheme, request.URL.Host = target.Scheme, target.Host
				return original.RoundTrip(request)
			})
			data, err := evidence.download(t.Context(), rules.CandidateAsset{
				Name: "desktop-smoke-result.json", URL: "https://github.com" + testRoot + "desktop-smoke-result.json",
				Digest: "sha256:" + sumHex([]byte(tc.payload)),
			})
			if (err == nil) != tc.want || (tc.want && string(data) != tc.payload) {
				t.Fatalf("download got len=%d err=%v, want success=%t", len(data), err, tc.want)
			}
			evidence.assets.Transport = original
			evidence.Close()
		})
	}
}
