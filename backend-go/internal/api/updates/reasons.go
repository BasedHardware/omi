package updates

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// The unit's reasons: one per way a request ends without the thing it asked for. The wire is
// Python's; the reason is what makes each branch countable.
const (
	ReasonRegistryConflict apix.Reason = "registry_conflict"
	ReasonManifestNotFound apix.Reason = "manifest_not_found"
	ReasonEvidenceRejected apix.Reason = "evidence_rejected"
	// ReasonDeviceUnknown: the device model is not one this service updates.
	ReasonDeviceUnknown apix.Reason = "device_unknown"
	// ReasonCurrentVersionUnparseable: the device's own version could not be read, so nothing
	// is recommended rather than everything.
	ReasonCurrentVersionUnparseable apix.Reason = "current_version_unparseable"
	// ReasonTargetVersionUnparseable: the requested version could not be read.
	ReasonTargetVersionUnparseable apix.Reason = "target_version_unparseable"
	// ReasonNoReleases: GitHub answered and has no firmware release at all.
	ReasonNoReleases apix.Reason = "no_releases"
	// ReasonNoCandidate: no release is eligible for this device and caller.
	ReasonNoCandidate apix.Reason = "no_candidate"
	// ReasonVersionNotFound: the named version is not published for this device.
	ReasonVersionNotFound apix.Reason = "version_not_found"
	// ReasonAssetMissing: the selected release has no installable asset.
	ReasonAssetMissing apix.Reason = "asset_missing"
	// ReasonAssetURLMissing: the selected asset has no download address.
	ReasonAssetURLMissing apix.Reason = "asset_url_missing"
	// ReasonNoLiveRelease: the platform has no live desktop release.
	ReasonNoLiveRelease apix.Reason = "no_live_release"
	// ReasonNoInstaller: the channel has no installer for the platform.
	ReasonNoInstaller apix.Reason = "no_installer"
	// ReasonNoFeed: no Windows update feed for the channel.
	ReasonNoFeed apix.Reason = "no_feed"
	// ReasonPreviewNotFound: no published preview for the slug or artifact.
	ReasonPreviewNotFound apix.Reason = "preview_not_found"
	// ReasonReleasesUnavailable: the release list could not be read and no last-known-good
	// copy exists. The client is told to ask again; it is never told "nothing".
	ReasonReleasesUnavailable apix.Reason = "releases_unavailable"
	// ReasonStoreUnavailable: a document the answer depends on could not be read.
	ReasonStoreUnavailable apix.Reason = "store_unavailable"
	// ReasonCacheClearFailed: the cache could not be cleared.
	ReasonCacheClearFailed apix.Reason = "cache_clear_failed"
)

// Reasons lists every reason the unit can emit, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonDeviceUnknown, ReasonCurrentVersionUnparseable, ReasonTargetVersionUnparseable, ReasonNoReleases,
		ReasonNoCandidate, ReasonVersionNotFound, ReasonAssetMissing, ReasonAssetURLMissing, ReasonNoLiveRelease,
		ReasonNoInstaller, ReasonNoFeed, ReasonPreviewNotFound, ReasonReleasesUnavailable, ReasonStoreUnavailable,
		ReasonCacheClearFailed, ReasonRegistryConflict, ReasonManifestNotFound, ReasonEvidenceRejected,
	}
}

// unavailable is the answer when the release list cannot be read: not an empty list.
func unavailable() *apix.Error {
	return &apix.Error{
		Status: 503, Reason: ReasonReleasesUnavailable, Detail: "Release information is temporarily unavailable",
		Header: map[string]string{"Retry-After": "60"},
	}
}

func notFound(reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: 404, Reason: reason, Detail: detail}
}
