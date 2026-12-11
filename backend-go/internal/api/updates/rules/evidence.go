package rules

import (
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"time"
)

// CandidateAsset is an immutable asset as GitHub reported it.
type CandidateAsset struct {
	Name   string `json:"name"`
	URL    string `json:"browser_download_url"`
	Digest string `json:"digest"`
}

// CandidateRelease preserves the explicit publication flags required for admission.
type CandidateRelease struct {
	Tag         string           `json:"tag_name"`
	Draft       *bool            `json:"draft"`
	Prerelease  *bool            `json:"prerelease"`
	PublishedAt string           `json:"published_at"`
	Body        string           `json:"body"`
	Assets      []CandidateAsset `json:"assets"`
}

const (
	stableZIP     = "Omi.zip"
	stableDMG     = "omi.dmg"
	betaZIP       = "Omi.Beta.zip"
	betaInstaller = "omi-beta.dmg"
	stableApp     = "com.omi.computer-macos"
	betaApp       = "com.omi.computer-macos.beta"
)

// ErrCandidateEvidence is a refusal of incomplete or contradictory GitHub evidence.
var ErrCandidateEvidence = errors.New("updates: candidate evidence rejected")

// Candidate is the release, exact asset identities and signed smoke contract to verify.
type Candidate struct {
	tag, version, build, published, signature string
	metadata                                  KeyValues
	assets                                    map[string]CandidateAsset
	emergency                                 bool
}

// InspectCandidate validates publication, age, metadata and unique immutable asset references.
func InspectCandidate(release CandidateRelease, tag string, emergency bool, now time.Time, maxAge time.Duration) (Candidate, error) {
	version, build, valid := macTag(tag, false)
	if !valid || release.Tag != tag || release.Draft == nil || *release.Draft ||
		release.Prerelease == nil || *release.Prerelease {
		return Candidate{}, ErrCandidateEvidence
	}
	published, err := time.Parse(time.RFC3339Nano, release.PublishedAt)
	age := now.Sub(published)
	if err != nil || !strings.HasSuffix(release.PublishedAt, "Z") || age < 0 || age > maxAge ||
		strings.Contains(release.PublishedAt, ",") || len(release.PublishedAt) > len("2006-01-02T15:04:05.000000Z") {
		return Candidate{}, ErrCandidateEvidence
	}
	metadata := ParseKeyValues(release.Body)
	signature := trimPy(metadata.TextOr("edSignature", ""))
	if signature == "" {
		return Candidate{}, ErrCandidateEvidence
	}
	names := []string{stableZIP, stableDMG, evidenceSmoke}
	if !emergency {
		if metadata.TextOr("channel", "") != "candidate" ||
			!strings.EqualFold(metadata.TextOr("isLive", ""), "false") ||
			trimPy(metadata.TextOr("betaEdSignature", "")) == "" {
			return Candidate{}, ErrCandidateEvidence
		}
		names = append(names, betaZIP, betaInstaller, evidenceSmokeBeta)
	}
	assets, err := selectCandidateAssets(release.Assets, tag, names)
	if err != nil {
		return Candidate{}, err
	}
	return Candidate{tag: tag, version: version, build: build, published: release.PublishedAt,
		signature: signature, metadata: metadata, assets: assets, emergency: emergency}, nil
}

func selectCandidateAssets(available []CandidateAsset, tag string, names []string) (map[string]CandidateAsset, error) {
	assets := make(map[string]CandidateAsset, len(names))
	for _, asset := range available {
		if trimPy(asset.Name) == "" || trimPy(asset.URL) == "" {
			return nil, ErrCandidateEvidence
		}
		if !slices.Contains(names, asset.Name) {
			continue
		}
		prefix := "https://github.com/BasedHardware/omi/releases/download/"
		if asset.URL != prefix+tag+"/"+asset.Name && asset.URL != prefix+strings.ReplaceAll(tag, "+", "%2B")+"/"+asset.Name {
			return nil, ErrCandidateEvidence
		}
		if _, duplicate := assets[asset.Name]; duplicate || !digestValue(asset.Digest) {
			return nil, ErrCandidateEvidence
		}
		assets[asset.Name] = asset
	}
	if len(assets) != len(names) {
		return nil, ErrCandidateEvidence
	}
	return assets, nil
}

func digestValue(value string) bool {
	hex, ok := strings.CutPrefix(value, "sha256:")
	return ok && hexLower(hex, 64)
}

// CandidateSourceSHA reports whether a provider SHA can name a Git commit.
func CandidateSourceSHA(value string) bool { return hexLower(value, 40) }

// Downloads lists the assets whose bytes must match GitHub's reported SHA-256 digests.
func (c Candidate) Downloads() []CandidateAsset {
	if c.emergency {
		return []CandidateAsset{c.assets[stableZIP], c.assets[stableDMG], c.assets[evidenceSmoke]}
	}
	return []CandidateAsset{c.assets[evidenceSmoke], c.assets[evidenceSmokeBeta]}
}

// SmokeAsset reports whether the bytes should be retained for validation after hashing.
func SmokeAsset(name string) bool { return name == evidenceSmoke || name == evidenceSmokeBeta }

// Manifest validates the smoke payloads and derives the registry document. The adapter
// verifies the byte digests for all Downloads before calling it.
func (c Candidate) Manifest(source string, smoke map[string][]byte) (Manifest, error) {
	if !CandidateSourceSHA(source) || !c.smokeOK(smoke[evidenceSmoke], source, false) ||
		(!c.emergency && !c.smokeOK(smoke[evidenceSmokeBeta], source, true)) {
		return Manifest{}, ErrCandidateEvidence
	}
	build, ok := Generation(c.build)
	if !ok {
		return Manifest{}, ErrCandidateEvidence
	}
	tier, evidence := tierSignedSmoke, evidenceSmokeBeta
	changelog := c.metadata.Changelog
	mandatory := slices.Contains([]string{"true", "1", "yes"}, strings.ToLower(c.metadata.TextOr("mandatory", "false")))
	if c.emergency {
		tier, evidence = tierEmergency, evidenceSmoke
		changelog, mandatory = nil, false
	}
	env := "desktop-backend-env-v1"
	fields := map[string]any{
		"schema_version": 1, "release_id": c.tag, "platform": string(MacOS), "version": c.version, "build_number": build,
		"app_source_sha": source, "zip_url": c.assets[stableZIP].URL, "zip_sha256": c.assets[stableZIP].Digest,
		"dmg_url": c.assets[stableDMG].URL, "dmg_sha256": c.assets[stableDMG].Digest, "ed_signature": c.signature,
		"qualification_evidence_asset": evidence, "qualification_evidence_sha256": c.assets[evidence].Digest,
		"qualification_tier": tier, "qualification_passed": false, "backend_mode": modeAppOnly,
		"environment_contract_version": env, "created_at": c.published, "published_at": c.published,
		"changelog": append([]string{}, changelog...), "mandatory": mandatory,
		"compatibility_contract": map[string]any{
			"schema_version": 1, "app_release_id": c.tag, "app_version": c.version, "app_build_number": build,
			"backend_mode": modeAppOnly, "environment_contract_version": env,
		},
	}
	manifest, refused := ValidateManifest(fields)
	if refused != nil {
		return Manifest{}, ErrCandidateEvidence
	}
	return manifest, nil
}

type smokeArtifact struct {
	Label  string `json:"label"`
	SHA256 string `json:"sha256"`
}

type callbackProof struct {
	Schema              int    `json:"schema"`
	Event               string `json:"event"`
	BundleID            string `json:"bundle_id"`
	MainActor           bool   `json:"main_actor"`
	Validated           bool   `json:"validated"`
	AuthorizationStatus *int   `json:"authorization_status"`
}

type smokeProof struct {
	OK        bool             `json:"ok"`
	Tag       string           `json:"release_tag"`
	Channel   string           `json:"expected_channel"`
	BundleID  string           `json:"bundle_id"`
	Version   string           `json:"version"`
	Build     string           `json:"build"`
	TeamID    string           `json:"team_id"`
	Source    string           `json:"source_sha"`
	Checks    []*string        `json:"checks"`
	Artifacts []*smokeArtifact `json:"artifacts"`
	Callback  *callbackProof   `json:"notification_callback_canary"`
}

func (c Candidate) smokeOK(raw []byte, source string, beta bool) bool {
	bundle, zip, dmg := stableApp, stableZIP, stableDMG
	if beta {
		bundle, zip, dmg = betaApp, betaZIP, betaInstaller
	}
	var proof smokeProof
	if err := json.Unmarshal(raw, &proof); err != nil || !proof.OK || proof.Tag != c.tag || proof.Channel != "beta" ||
		proof.BundleID != bundle || proof.Version != c.version || proof.Build != c.build || proof.TeamID != "9536L8KLMP" || proof.Source != source {
		return false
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
		required = append(required,
			"Signed app launches and remains alive",
			"Signed artifact Keychain write/read/delete canary passed",
			"Signed app relaunched for UserNotifications callback canary",
			"UserNotifications settings callback completion canary passed",
		)
		callback := proof.Callback
		if callback == nil || callback.Schema != 1 || callback.Event != "user-notifications-settings-callback-completed" ||
			callback.BundleID != bundle || !callback.MainActor || !callback.Validated || callback.AuthorizationStatus == nil {
			return false
		}
	}
	checks := make(map[string]bool, len(proof.Checks))
	for _, check := range proof.Checks {
		if check == nil {
			return false
		}
		checks[*check] = true
	}
	for _, check := range required {
		if !checks[check] {
			return false
		}
	}
	if c.emergency {
		return true
	}
	observed := map[string]string{}
	for _, artifact := range proof.Artifacts {
		if artifact == nil {
			return false
		}
		observed[artifact.Label] = "sha256:" + artifact.SHA256
	}
	return observed["sparkle_zip"] == c.assets[zip].Digest && observed["dmg"] == c.assets[dmg].Digest
}
