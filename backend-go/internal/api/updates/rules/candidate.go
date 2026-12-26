package rules

import (
	"encoding/json"
	"slices"
	"strings"
	"time"
)

const (
	// StableSmoke and BetaSmoke are the evidence assets bound to both installers.
	StableSmoke = evidenceSmoke
	// BetaSmoke names the identity-specific behavioral evidence.
	BetaSmoke = evidenceSmokeBeta
)

// Candidate is a published non-live release, before its signed artifacts are checked.
type Candidate struct {
	tag, version, build, published string
	metadata                       KeyValues
	assets                         map[string]map[string]any
	emergency                      bool
}

// PublishedCandidate checks the release identity and admission window before any source reads.
func PublishedCandidate(tag string, release map[string]any, now time.Time, maxSeconds int64, emergency bool) (Candidate, bool) {
	version, build, ok := macTag(tag, true)
	if !ok || release["tag_name"] != tag || release["draft"] != false || release["prerelease"] != false {
		return Candidate{}, false
	}
	kv := ParseKeyValues(textOf(release["body"]))
	if !emergency && (kv.TextOr("channel", "") != "candidate" || !strings.EqualFold(kv.TextOr("isLive", ""), "false")) {
		return Candidate{}, false
	}
	published := textOf(release["published_at"])
	t, err := time.Parse(time.RFC3339Nano, published)
	if err != nil || !strings.HasSuffix(published, "Z") || len(published) > 27 || strings.Contains(published, ",") || maxSeconds <= 0 || now.Before(t) || now.Unix()-t.Unix() > maxSeconds || (now.Unix()-t.Unix() == maxSeconds && now.Nanosecond() > t.Nanosecond()) {
		return Candidate{}, false
	}
	return Candidate{emergency: emergency, tag: tag, version: version, build: build, published: published, metadata: kv}, true
}

// BindAssets accepts only a unique canonical URL and digest for each required asset.
func (c *Candidate) BindAssets(raw any) bool {
	rows, ok := raw.([]any)
	if !ok {
		return false
	}
	names := []string{"Omi.zip", "omi.dmg", "Omi.Beta.zip", "omi-beta.dmg", StableSmoke, BetaSmoke}
	if c.emergency {
		names = []string{"Omi.zip", "omi.dmg", StableSmoke}
	}
	c.assets = map[string]map[string]any{}
	for _, row := range rows {
		asset := objectOf(row)
		name := textOf(asset["name"])
		url := textOf(asset["browser_download_url"])
		if name == "" || url == "" {
			return false
		}
		if _, isText := asset["digest"].(string); !isText && asset["digest"] != nil {
			return false
		}
		if !slices.Contains(names, name) {
			continue
		}
		expected := "https://github.com/BasedHardware/omi/releases/download/" + c.tag + "/" + name
		if c.assets[name] != nil || (url != expected && url != strings.Replace(expected, "+", "%2B", 1)) {
			return false
		}
		if _, err := requireSHA256(asset, "digest"); err != nil {
			return false
		}
		c.assets[name] = asset
	}
	return len(c.assets) == len(names)
}

// AssetURL is set only for one of the six verified release assets.
func (c *Candidate) AssetURL(name string) string {
	return textOf(c.assets[name]["browser_download_url"])
}

// Digest gives the publisher-provided SHA-256 for a required artifact.
func (c *Candidate) Digest(name string) string { return textOf(c.assets[name]["digest"]) }

// SignedManifest retains the stable archive and the Beta smoke proof under schema v1.
func (c *Candidate) SignedManifest(source string, stable, beta []byte) (Manifest, bool) {
	if !c.smoke(stable, source, false) || (!c.emergency && !c.smoke(beta, source, true)) {
		return Manifest{}, false
	}
	signature := trimPy(c.metadata.TextOr("edSignature", ""))
	if signature == "" || (!c.emergency && trimPy(c.metadata.TextOr("betaEdSignature", "")) == "") {
		return Manifest{}, false
	}
	build, ok := Generation(c.build)
	if !ok {
		return Manifest{}, false
	}
	tier, proof := tierSignedSmoke, BetaSmoke
	changelog := c.metadata.Changelog
	mandatory := slices.Contains([]string{"yes", "true", "1"}, strings.ToLower(c.metadata.TextOr("mandatory", "")))
	if c.emergency {
		tier, proof = tierEmergency, StableSmoke
		changelog = []string{}
		mandatory = false
	}
	const env = "desktop-backend-env-v1"
	m, refused := ValidateManifest(map[string]any{
		"schema_version": 1, "release_id": c.tag, "platform": "macos", "version": c.version, "build_number": build, "app_source_sha": source,
		"zip_url": c.AssetURL("Omi.zip"), "zip_sha256": c.Digest("Omi.zip"), "dmg_url": c.AssetURL("omi.dmg"), "dmg_sha256": c.Digest("omi.dmg"),
		"ed_signature": signature, "qualification_evidence_asset": proof, "qualification_evidence_sha256": c.Digest(proof),
		"qualification_tier": tier, "qualification_passed": false, "backend_mode": modeAppOnly,
		"compatibility_contract":       map[string]any{"schema_version": 1, "app_release_id": c.tag, "app_version": c.version, "app_build_number": build, "backend_mode": modeAppOnly, "environment_contract_version": env},
		"environment_contract_version": env, "created_at": c.published, "published_at": c.published, "changelog": changelog,
		"mandatory": mandatory,
	})
	return m, refused == nil
}

func (c *Candidate) smoke(raw []byte, source string, beta bool) bool {
	bundle, zip, dmg := "com.omi.computer-macos", "Omi.zip", "omi.dmg"
	if beta {
		bundle += ".beta"
		zip, dmg = "Omi.Beta.zip", "omi-beta.dmg"
	}
	var result map[string]any
	if !json.Valid(raw) {
		return false
	}
	dec := json.NewDecoder(strings.NewReader(string(raw)))
	dec.UseNumber()
	if dec.Decode(&result) != nil {
		return false
	}
	for key, value := range map[string]any{"release_tag": c.tag, "expected_channel": "beta", "bundle_id": bundle, "version": c.version, "build": c.build, "team_id": "9536L8KLMP", "source_sha": source} {
		if result[key] != value {
			return false
		}
	}
	if !isOne(result["ok"]) || !passedChecks(result["checks"], beta) {
		return false
	}
	if beta && !callbackValid(objectOf(result["notification_callback_canary"]), bundle) {
		return false
	}
	return c.emergency || artifactsMatch(result["artifacts"], c.Digest(zip), c.Digest(dmg))
}

func passedChecks(raw any, beta bool) bool {
	rows, ok := raw.([]any)
	if !ok {
		return false
	}
	checks := map[string]bool{}
	for _, row := range rows {
		name, valid := asString(row)
		if !valid {
			return false
		}
		checks[name] = true
	}
	required := []string{
		"Launch + identity metadata is aligned",
		"Auth persistence prerequisites: signing identity and Keychain-compatible entitlements are sane",
		"Backend routing config matches the declared external backend",
		"Sparkle/update metadata and authoritative ZIP artifacts are present",
		"Native helper/runtime bundle integrity passed",
		"Local storage/database package surface is present",
		"Signed desktop artifact smoke completed",
	}
	if beta {
		required = append(required, "Signed app launches and remains alive", "Signed artifact Keychain write/read/delete canary passed", "Signed app relaunched for UserNotifications callback canary", "UserNotifications settings callback completion canary passed")
	}
	for _, name := range required {
		if !checks[name] {
			return false
		}
	}
	return true
}

func callbackValid(callback map[string]any, bundle string) bool {
	_, integer := asInt(callback["authorization_status"])
	_, boolean := callback["authorization_status"].(bool)
	return (integer || boolean) && isOne(callback["schema"]) && callback["event"] == "user-notifications-settings-callback-completed" && callback["bundle_id"] == bundle && isOne(callback["main_actor"]) && isOne(callback["validated"])
}

func artifactsMatch(raw any, zip, dmg string) bool {
	items, ok := raw.([]any)
	if !ok {
		return false
	}
	seen := map[string]string{}
	for _, item := range items {
		row := objectOf(item)
		if row == nil {
			return false
		}
		if digest, ok := asString(row["sha256"]); ok {
			seen[textOf(row["label"])] = "sha256:" + digest
		}
	}
	return seen["sparkle_zip"] == zip && seen["dmg"] == dmg
}
