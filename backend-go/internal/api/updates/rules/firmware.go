package rules

import (
	"cmp"
	"slices"
	"strings"
)

// Device is a firmware target. The set is closed.
type Device uint8

// The devices.
const (
	DevKit1 Device = iota + 1
	DevKit2
	OpenGlass
	CV1
	Glass
)

// Devices lists every Device value.
func Devices() []Device { return []Device{DevKit1, DevKit2, OpenGlass, CV1, Glass} }

// DeviceFor maps the model string a device reports to its firmware target. Matching is
// exact; an unknown model has no firmware.
func DeviceFor(model string) (Device, bool) {
	switch model {
	case "Omi DevKit 2":
		return DevKit2, true
	case "Friend DevKit 1", "Friend":
		return DevKit1, true
	case "OpenGlass":
		return OpenGlass, true
	case "Omi CV 1", "nrf5340":
		return CV1, true
	case "OMI Glass", "OmiGlass":
		return Glass, true
	}
	return 0, false
}

// ReleasePrefix is the tag prefix of a device's firmware releases ("Omi_CV1_v3.0.15").
func ReleasePrefix(d Device) string {
	switch d {
	case DevKit2:
		return "Omi_DK2"
	case OpenGlass:
		return "OpenGlass"
	case CV1:
		return "Omi_CV1"
	case Glass:
		return "OmiGlass"
	case DevKit1:
		return "Friend"
	}
	return "Friend"
}

// FirmwareTag reports whether a tag is a firmware release of any device. The release list
// cached under the firmware key holds exactly the releases this accepts.
func FirmwareTag(tag string) bool {
	for _, d := range Devices() {
		if firmwareTagOf(ReleasePrefix(d), tag) {
			return true
		}
	}
	return false
}

// firmwareTagOf matches ^<prefix>_v<n>(.<n>){1,2}$, ignoring case.
func firmwareTagOf(prefix, tag string) bool {
	rest, ok := firmwareTagStart(prefix, tag)
	if !ok {
		return false
	}
	fields := strings.Split(dropFinalNewline(rest), ".")
	if len(fields) < 2 || len(fields) > 3 {
		return false
	}
	for _, field := range fields {
		if field == "" || asciiDigits(field) != len(field) {
			return false
		}
	}
	return true
}

// firmwareTagStart matches ^<prefix>_v, ignoring case, and returns what follows.
func firmwareTagStart(prefix, tag string) (string, bool) {
	return cutPrefixFold(tag, prefix+"_v")
}

// Firmware selection keys.
const (
	keyFirmwareVersion = "release_firmware_version"
	keyMinFirmware     = "minimum_firmware_required"
)

// candidate is a release the caller may receive, with the firmware version it advertises.
type candidate struct {
	release Release
	version Version
}

// candidates returns the published releases of one device that the caller may receive, in
// list order. With current set, only releases strictly newer than it whose minimum firmware
// it meets.
func candidates(releases []Release, d Device, c Caller, explicit bool, current *Version) []candidate {
	prefix := ReleasePrefix(d)
	var out []candidate
	for _, release := range releases {
		if release.Draft || release.Prerelease || release.PublishedAt == "" || release.Tag == "" {
			continue
		}
		if !firmwareTagOf(prefix, release.Tag) || !BootloaderDeclarationValid(release.Body) {
			continue
		}
		kv := ParseKeyValues(release.Body)
		if ReleaseEligibility(kv, c, explicit) != Eligible {
			continue
		}
		version, ok := ParseFirmwareVersion(kv.TextOr(keyFirmwareVersion, ""))
		if !ok || (current != nil && !upgradeFrom(*current, version, kv)) {
			continue
		}
		out = append(out, candidate{release: release, version: version})
	}
	return out
}

// upgradeFrom reports whether a release is an update for a device on current: strictly
// newer, and current is at least the release's minimum. An unreadable minimum is no minimum.
func upgradeFrom(current, release Version, kv KeyValues) bool {
	if release.Compare(current) <= 0 {
		return false
	}
	minimum, ok := ParseFirmwareVersion(kv.TextOr(keyMinFirmware, ""))
	return !ok || current.Compare(minimum) >= 0
}

// LatestFirmware picks the highest eligible version strictly newer than current.
func LatestFirmware(releases []Release, d Device, current Version, c Caller) (Release, bool) {
	return highest(candidates(releases, d, c, false, &current))
}

// StableFirmware picks the highest eligible version whatever the device runs: the way back
// to official firmware. It carries no caller identity, so audience releases are not offered.
func StableFirmware(releases []Release, d Device, bootloader string) (Release, bool) {
	return highest(candidates(releases, d, Caller{Bootloader: bootloader}, false, nil))
}

// FirmwareByVersion picks the latest published release that advertises exactly target. Naming
// a version ignores rollout_percent (support and reverts); a blocked release stays hidden.
func FirmwareByVersion(releases []Release, d Device, target Version, bootloader string) (Release, bool) {
	var matching []Release
	for _, c := range candidates(releases, d, Caller{Bootloader: bootloader}, true, nil) {
		if c.version.Compare(target) == 0 {
			matching = append(matching, c.release)
		}
	}
	if len(matching) == 0 {
		return Release{}, false
	}
	NewestFirst(matching)
	return matching[0], true
}

// highest is the candidate with the highest firmware version. Publish time only breaks ties,
// so a backport published later never beats it; full ties keep the first in the list.
func highest(found []candidate) (Release, bool) {
	if len(found) == 0 {
		return Release{}, false
	}
	return slices.MaxFunc(found, func(a, b candidate) int {
		return cmp.Or(a.version.Compare(b.version), strings.Compare(a.release.PublishedAt, b.release.PublishedAt))
	}).release, true
}

// NeedsUID reports whether any release could use the caller's account: a uid allowlist on
// any release, or a partial rollout of this device's firmware when the request has no
// device id to bucket by. Only then is the caller's token verified.
func NeedsUID(releases []Release, d Device, deviceID string) bool {
	hasDevice := trimPy(deviceID) != ""
	prefix := ReleasePrefix(d)
	for _, release := range releases {
		kv := ParseKeyValues(release.Body)
		if kv.Has(keyAllowUIDs) {
			return true
		}
		if hasDevice {
			continue
		}
		if _, ok := firmwareTagStart(prefix, release.Tag); !ok {
			continue
		}
		if percent, ok := rolloutPercent(kv); ok && percent > 0 && percent < 100 {
			return true
		}
	}
	return false
}

// Text is an optional string: Set is false for a JSON null.
type Text struct {
	Value string
	Set   bool
}

func optional(kv KeyValues, key string) Text {
	value, ok := kv.Text(key)
	return Text{Value: value, Set: ok}
}

// Offer is the firmware a device is told to install.
type Offer struct {
	Version           Text
	MinVersion        Text
	MinAppVersion     Text
	MinAppVersionCode Text
	URL               string
	Steps             []string
	LegacySecureDFU   bool
	// Changelog is a list when the release has a changelog key; otherwise the wire value is
	// the empty string.
	Changelog    []string
	HasChangelog bool
}

// OfferFault says why a selected release cannot be served. The set is closed.
type OfferFault uint8

// The offer faults.
const (
	OfferOK OfferFault = iota + 1
	OfferNoBin
	OfferNoOTAZip
	OfferNoURL
)

// OfferFaults lists every OfferFault value.
func OfferFaults() []OfferFault { return []OfferFault{OfferOK, OfferNoBin, OfferNoOTAZip, OfferNoURL} }

// FirmwareOffer builds the response for a selected release. Glass firmware is the first
// ".bin" asset; every other device takes the first OTA zip.
func FirmwareOffer(d Device, release Release) (Offer, OfferFault) {
	asset, fault := firmwareAsset(d, release.Assets)
	if fault != OfferOK {
		return Offer{}, fault
	}
	if asset.URL == "" {
		return Offer{}, OfferNoURL
	}
	kv := ParseKeyValues(release.Body)
	steps := kv.Steps
	if steps == nil {
		steps = []string{}
	}
	return Offer{
		Version:           optional(kv, keyFirmwareVersion),
		MinVersion:        optional(kv, keyMinFirmware),
		MinAppVersion:     optional(kv, "minimum_app_version"),
		MinAppVersionCode: optional(kv, "minimum_app_version_code"),
		URL:               asset.URL,
		Steps:             steps,
		LegacySecureDFU:   strings.ToLower(trimPy(kv.TextOr("is_legacy_secure_dfu", "True"))) != "false",
		Changelog:         kv.Changelog,
		HasChangelog:      kv.HasChangelog,
	}, OfferOK
}

func firmwareAsset(d Device, assets []Asset) (Asset, OfferFault) {
	if d == Glass {
		for _, asset := range assets {
			if strings.HasSuffix(asset.Name, ".bin") {
				return asset, OfferOK
			}
		}
		return Asset{}, OfferNoBin
	}
	for _, asset := range assets {
		if strings.Contains(strings.ToLower(asset.Name), "ota") && strings.HasSuffix(asset.Name, ".zip") {
			return asset, OfferOK
		}
	}
	return Asset{}, OfferNoOTAZip
}
