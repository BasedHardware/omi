package rules

import (
	"slices"
	"strings"
	"unicode"
)

// Manifest is one validated desktop release manifest, version 1: the immutable record a
// channel pointer names. It keeps the document exactly as validated, because the contract
// distinguishes an absent optional field from a present one and digests the whole document.
type Manifest struct{ fields map[string]any }

// Fields returns a copy of the document, for storage and for the wire.
func (m Manifest) Fields() map[string]any {
	return objectOf(deepCopy(m.fields))
}

func (m Manifest) text(key string) string {
	return textOf(m.fields[key])
}

// ReleaseID is the release tag, "v<version>+<build>-macos".
func (m Manifest) ReleaseID() string { return m.text("release_id") }

// Platform is always macos in version 1.
func (m Manifest) Platform() Platform { return Platform(m.text("platform")) }

// Version is the marketing version, without the build.
func (m Manifest) Version() string { return m.text("version") }

// BuildNumber is the build, a positive integer.
func (m Manifest) BuildNumber() int64 {
	n, _ := asInt(m.fields["build_number"])
	return n
}

// Tier and Passed are the evidence class the manifest was admitted on.
func (m Manifest) Tier() string { return m.text("qualification_tier") }

// Passed is the evidence truth recorded with Tier.
func (m Manifest) Passed() bool {
	return boolOf(m.fields["qualification_passed"])
}

// Equal reports whether two manifests are the same document.
func (m Manifest) Equal(o Manifest) bool {
	a, okA := CanonicalJSON(m.fields, false)
	b, okB := CanonicalJSON(o.fields, false)
	return okA && okB && a == b
}

// Canonical is the manifest's canonical JSON, the bytes its digests are computed over.
func (m Manifest) Canonical(asciiOnly bool) string {
	text, _ := CanonicalJSON(m.fields, asciiOnly)
	return text
}

const (
	evidenceSmoke     = "desktop-smoke-result.json"
	evidenceSmokeBeta = "desktop-smoke-result-beta.json"
	tierT2            = "T2"
	tierSignedSmoke   = "signed-smoke"
	tierEmergency     = "emergency"
	modeAppOnly       = "app_only"
	modeBackend       = "backend_required"
)

func backendFields() []string {
	return []string{"desktop_backend_source_sha", "desktop_backend_oci_index_digest", "desktop_backend_platform_digest"}
}

func optionalManifestFields() []string {
	return append(backendFields(), "published_at", "changelog", "mandatory")
}

func requiredManifestFields() []string {
	return []string{
		"schema_version", "release_id", "platform", "version", "build_number", "app_source_sha", "zip_url",
		"zip_sha256", "dmg_url", "dmg_sha256", "ed_signature", "qualification_evidence_asset",
		"qualification_evidence_sha256", "qualification_tier", "qualification_passed", "backend_mode",
		"compatibility_contract", "environment_contract_version", "created_at",
	}
}

// exactFields refuses a document that lacks a required field or carries an unknown one.
func exactFields(data map[string]any, required, optional []string, label string) *RefusalError {
	for _, field := range required {
		if _, ok := data[field]; !ok {
			return refuse(RefusalPrecondition, label+"_missing_field")
		}
	}
	for field := range data {
		if !slices.Contains(required, field) && !slices.Contains(optional, field) {
			return refuse(RefusalState, label+"_unknown_field")
		}
	}
	return nil
}

func requireString(data map[string]any, key string) (string, *RefusalError) {
	value, ok := asString(data[key])
	if !ok || trimPy(value) == "" {
		return "", refuse(RefusalParameter, key+"_not_text")
	}
	if value != trimPy(value) {
		return "", refuse(RefusalState, key+"_padded")
	}
	return value, nil
}

func requireSourceSHA(data map[string]any, key string) (string, *RefusalError) {
	value, err := requireString(data, key)
	if err != nil {
		return "", err
	}
	if !hexLower(value, 40) {
		return "", refuse(RefusalParameter, key+"_not_sha")
	}
	return value, nil
}

func requireSHA256(data map[string]any, key string) (string, *RefusalError) {
	value, err := requireString(data, key)
	if err != nil {
		return "", err
	}
	digest, ok := strings.CutPrefix(value, "sha256:")
	if !ok || !hexLower(digest, 64) {
		return "", refuse(RefusalState, key+"_not_sha256")
	}
	return value, nil
}

func requireTimestamp(data map[string]any, key string) *RefusalError {
	value, err := requireString(data, key)
	if err != nil {
		return err
	}
	local, ok := strings.CutSuffix(value, "Z")
	if !ok || !isoDateTime(local) {
		return refuse(RefusalParameter, key+"_not_rfc3339")
	}
	return nil
}

// macTag matches v<n>.<n>[.<n>]+<build>-macos with a build that has no leading zero.
func macTag(tag string, patchRequired bool) (version, build string, ok bool) {
	rest, found := strings.CutPrefix(tag, "v")
	if !found {
		return "", "", false
	}
	rest, found = strings.CutSuffix(rest, "-macos")
	if !found {
		return "", "", false
	}
	version, build, found = strings.Cut(rest, "+")
	if !found || build == "" || build[0] == '0' || asciiDigits(build) != len(build) {
		return "", "", false
	}
	fields := strings.Split(version, ".")
	if len(fields) < 2 || len(fields) > 3 || (patchRequired && len(fields) != 3) {
		return "", "", false
	}
	for _, field := range fields {
		if field == "" || asciiDigits(field) != len(field) {
			return "", "", false
		}
	}
	return version, build, true
}

// ValidateManifest checks a decoded document against the version 1 contract and returns it
// unchanged when valid. The order of the checks is the contract's, so the first violation
// reported is the same one.
func ValidateManifest(raw map[string]any) (Manifest, *RefusalError) {
	if raw == nil {
		return Manifest{}, refuse(RefusalParameter, "manifest_not_object")
	}
	data := objectOf(deepCopy(raw))
	checks := []func(map[string]any) *RefusalError{
		func(d map[string]any) *RefusalError {
			return exactFields(d, requiredManifestFields(), optionalManifestFields(), "manifest")
		},
		manifestIdentity, manifestArtifacts, manifestEvidence, manifestBackend, manifestTimes, manifestCompatibility,
	}
	for _, check := range checks {
		if err := check(data); err != nil {
			return Manifest{}, err
		}
	}
	return Manifest{fields: data}, nil
}

func isOne(value any) bool {
	if n, ok := asInt(value); ok {
		return n == 1
	}
	truth, ok := value.(bool)
	return ok && truth
}

func manifestIdentity(d map[string]any) *RefusalError {
	if !isOne(d["schema_version"]) {
		return refuse(RefusalState, "schema_version")
	}
	if textOf(d["platform"]) != string(MacOS) {
		return refuse(RefusalState, "platform_not_macos")
	}
	releaseID, err := requireString(d, "release_id")
	if err != nil {
		return err
	}
	tagVersion, tagBuild, ok := macTag(releaseID, false)
	if !ok {
		return refuse(RefusalState, "release_id_form")
	}
	version, err := requireString(d, "version")
	if err != nil {
		return err
	}
	build, isInt := asInt(d["build_number"])
	if !isInt || build <= 0 {
		return refuse(RefusalParameter, "build_number_not_positive_integer")
	}
	if version != tagVersion {
		return refuse(RefusalState, "version_not_release_id")
	}
	if pyIntText(build) != tagBuild {
		return refuse(RefusalState, "build_number_not_release_id")
	}
	_, err = requireSourceSHA(d, "app_source_sha")
	return err
}

func pyIntText(n int64) string {
	digits := []byte{}
	for ; n > 0; n /= 10 {
		digits = append(digits, byte('0'+n%10))
	}
	slices.Reverse(digits)
	return string(digits)
}

func manifestArtifacts(d map[string]any) *RefusalError {
	releaseID := textOf(d["release_id"])
	if err := requireAssetURL(d, "zip_url", releaseID, assetSparkleZip); err != nil {
		return err
	}
	if _, err := requireSHA256(d, "zip_sha256"); err != nil {
		return err
	}
	if err := requireAssetURL(d, "dmg_url", releaseID, assetDMG); err != nil {
		return err
	}
	if _, err := requireSHA256(d, "dmg_sha256"); err != nil {
		return err
	}
	_, err := requireString(d, "ed_signature")
	return err
}

// evidenceAsset matches qualification-evidence-<name>.json with a non-empty name and no "/".
func evidenceAsset(name string) bool {
	middle, ok := strings.CutPrefix(name, "qualification-evidence-")
	if !ok {
		return false
	}
	middle, ok = strings.CutSuffix(middle, ".json")
	return ok && middle != "" && !strings.Contains(middle, "/")
}

func manifestEvidence(d map[string]any) *RefusalError {
	asset, err := requireString(d, "qualification_evidence_asset")
	if err != nil {
		return err
	}
	if !evidenceAsset(asset) && asset != evidenceSmoke && asset != evidenceSmokeBeta {
		return refuse(RefusalParameter, "evidence_asset_name")
	}
	if _, err := requireSHA256(d, "qualification_evidence_sha256"); err != nil {
		return err
	}
	tier := textOf(d["qualification_tier"])
	passed, isBool := d["qualification_passed"].(bool)
	truth := (tier == tierT2 && passed) || (tier == tierSignedSmoke && !passed) || (tier == tierEmergency && !passed)
	switch {
	case !isBool || !truth:
		return refuse(RefusalState, "evidence_truth")
	case tier == tierT2 && !evidenceAsset(asset):
		return refuse(RefusalState, "t2_evidence_asset")
	case tier == tierEmergency && asset != evidenceSmoke:
		return refuse(RefusalState, "emergency_evidence_asset")
	case tier == tierSignedSmoke && asset != evidenceSmokeBeta:
		return refuse(RefusalState, "signed_smoke_evidence_asset")
	}
	return nil
}

func manifestBackend(d map[string]any) *RefusalError {
	mode := textOf(d["backend_mode"])
	if mode != modeAppOnly && mode != modeBackend {
		return refuse(RefusalParameter, "backend_mode")
	}
	present := 0
	for _, field := range backendFields() {
		if _, ok := d[field]; ok {
			present++
		}
	}
	if mode == modeAppOnly {
		if present > 0 {
			return refuse(RefusalState, "app_only_has_backend_fields")
		}
		return nil
	}
	if present != len(backendFields()) {
		return refuse(RefusalPrecondition, "backend_required_missing_field")
	}
	source, err := requireSourceSHA(d, "desktop_backend_source_sha")
	if err != nil {
		return err
	}
	if !sameScalar(source, d["app_source_sha"]) {
		return refuse(RefusalState, "backend_source_not_app_source")
	}
	index, err := requireSHA256(d, "desktop_backend_oci_index_digest")
	if err != nil {
		return err
	}
	child, err := requireSHA256(d, "desktop_backend_platform_digest")
	if err != nil {
		return err
	}
	if index == child {
		return refuse(RefusalState, "backend_digests_identical")
	}
	return nil
}

// environmentContract matches desktop-backend-env-v<n> with n positive and no leading zero.
func environmentContract(value string) bool {
	number, ok := strings.CutPrefix(value, "desktop-backend-env-v")
	if !ok || number == "" || number[0] < '1' || number[0] > '9' {
		return false
	}
	for _, r := range number[1:] {
		if !unicode.IsDigit(r) {
			return false
		}
	}
	return true
}

func manifestTimes(d map[string]any) *RefusalError {
	contract, err := requireString(d, "environment_contract_version")
	if err != nil {
		return err
	}
	if !environmentContract(contract) {
		return refuse(RefusalState, "environment_contract_form")
	}
	if err := requireTimestamp(d, "created_at"); err != nil {
		return err
	}
	if _, ok := d["published_at"]; ok {
		if err := requireTimestamp(d, "published_at"); err != nil {
			return err
		}
	}
	if raw, ok := d["changelog"]; ok {
		items, isList := raw.([]any)
		if !isList {
			return refuse(RefusalParameter, "changelog_not_list")
		}
		for _, item := range items {
			if text, isText := item.(string); !isText || trimPy(text) == "" {
				return refuse(RefusalParameter, "changelog_item")
			}
		}
	}
	if raw, ok := d["mandatory"]; ok {
		if _, isBool := raw.(bool); !isBool {
			return refuse(RefusalParameter, "mandatory_not_boolean")
		}
	}
	return nil
}

func manifestCompatibility(d map[string]any) *RefusalError {
	contract, ok := d["compatibility_contract"].(map[string]any)
	if !ok {
		return refuse(RefusalParameter, "compatibility_not_object")
	}
	mirrored := []string{"app_release_id", "app_version", "app_build_number", "backend_mode", "environment_contract_version"}
	sources := []string{"release_id", "version", "build_number", "backend_mode", "environment_contract_version"}
	if d["backend_mode"] == modeBackend {
		mirrored = append(mirrored, backendFields()...)
		sources = append(sources, backendFields()...)
	}
	if err := exactFields(contract, append([]string{"schema_version"}, mirrored...), nil, "compatibility"); err != nil {
		return err
	}
	if !isOne(contract["schema_version"]) {
		return refuse(RefusalState, "compatibility_schema_version")
	}
	for i, field := range mirrored {
		if !sameScalar(contract[field], d[sources[i]]) {
			return refuse(RefusalState, "compatibility_"+field)
		}
	}
	return nil
}

// sameScalar compares two decoded scalars; a list or an object equals nothing.
func sameScalar(a, b any) bool {
	switch x := a.(type) {
	case string:
		y, ok := b.(string)
		return ok && x == y
	case bool:
		y, ok := b.(bool)
		return ok && x == y
	}
	x, okA := asInt(a)
	y, okB := asInt(b)
	return okA && okB && x == y
}
