package updates

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// appChannelHeader is the client's own statement of its build channel.
const appChannelHeader = "X-Omi-App-Channel"

type firmwareRoute uint8

const (
	firmwareLatest firmwareRoute = iota + 1
	firmwareStable
	firmwareVersion
)

// firmwareRequest is a decoded firmware request.
type firmwareRequest struct {
	route      firmwareRoute
	model      string
	revision   string
	version    string
	deviceID   string
	bootloader string
	appChannel string
}

func decodeFirmware(route firmwareRoute) func(apix.Input) (firmwareRequest, *apix.Error) {
	return func(in apix.Input) (firmwareRequest, *apix.Error) {
		q := query{in: in}
		req := firmwareRequest{route: route, model: q.required("device_model")}
		switch route {
		case firmwareLatest:
			req.revision = q.required("firmware_revision")
			q.required("hardware_revision")
			q.required("manufacturer_name")
			req.deviceID = q.optional("device_id")
			req.appChannel = rules.AppChannel(in.Header(appChannelHeader))
		case firmwareVersion:
			req.version = q.required("version")
		case firmwareStable:
		}
		req.bootloader = q.optional("bootloader_sha256")
		return req, q.refused()
	}
}

// firmware answers the three firmware routes. The order is Python's: the device, the
// versions the request itself names, then the release list, then the choice.
func (u unit) firmware(ctx context.Context, call apix.Call, req firmwareRequest) (rules.Offer, error) {
	device, ok := rules.DeviceFor(req.model)
	if !ok {
		return rules.Offer{}, notFound(ReasonDeviceUnknown, "Device not found")
	}
	var current, target rules.Version
	if req.route == firmwareLatest {
		if current, ok = rules.ParseFirmwareVersion(req.revision); !ok {
			return rules.Offer{}, &apix.Error{
				Status: 400, Reason: ReasonCurrentVersionUnparseable, Detail: "Could not determine current firmware version",
			}
		}
	}
	if req.route == firmwareVersion {
		if target, ok = rules.ParseFirmwareVersion(req.version); !ok {
			return rules.Offer{}, &apix.Error{
				Status: 400, Reason: ReasonTargetVersionUnparseable, Detail: "Could not parse requested firmware version",
			}
		}
	}
	list, err := u.ports.Releases.Load(ctx, call, FeedFirmware)
	if err != nil {
		return rules.Offer{}, releasesError(err)
	}
	if len(list.Releases) == 0 {
		return rules.Offer{}, notFound(ReasonNoReleases, "No releases found for the repository")
	}
	var release rules.Release
	var found bool
	none := notFound(ReasonNoCandidate, "No suitable firmware update found for your device version.")
	switch req.route {
	case firmwareLatest:
		release, found = rules.LatestFirmware(list.Releases, device, current, callerOf(call, req, list.Releases, device))
	case firmwareStable:
		release, found = rules.StableFirmware(list.Releases, device, req.bootloader)
		none = notFound(ReasonNoCandidate, "No stable firmware found for your device.")
	case firmwareVersion:
		release, found = rules.FirmwareByVersion(list.Releases, device, target, req.bootloader)
		none = notFound(ReasonVersionNotFound, "Requested firmware version not found for your device.")
	}
	if !found {
		return rules.Offer{}, none
	}
	return offerOf(device, release)
}

// callerOf describes who asks. The account is used only when some release could use it, so
// a request that needs no account is bucketed exactly as an anonymous one.
func callerOf(call apix.Call, req firmwareRequest, releases []rules.Release, device rules.Device) rules.Caller {
	caller := rules.Caller{Known: true, Channel: req.appChannel, DeviceID: req.deviceID, Bootloader: req.bootloader}
	if rules.NeedsUID(releases, device, req.deviceID) {
		if uid := call.AudienceUID(); uid != "" {
			sum := sha256.Sum256([]byte(uid))
			caller.UIDHash = hex.EncodeToString(sum[:])
		}
	}
	if identifier, ok := rules.RolloutIdentifier(req.deviceID, true, caller.UIDHash); ok {
		caller.Bucket, caller.HasBucket = rules.Bucket(sha256.Sum256([]byte(identifier))), true
	}
	return caller
}

func offerOf(device rules.Device, release rules.Release) (rules.Offer, error) {
	offer, fault := rules.FirmwareOffer(device, release)
	switch fault {
	case rules.OfferOK:
		return offer, nil
	case rules.OfferNoBin:
		return rules.Offer{}, &apix.Error{Status: 500, Reason: ReasonAssetMissing, Detail: "No firmware .bin file found in the selected release"}
	case rules.OfferNoOTAZip:
		return rules.Offer{}, &apix.Error{Status: 500, Reason: ReasonAssetMissing, Detail: "No OTA zip found in the selected release"}
	case rules.OfferNoURL:
	}
	return rules.Offer{}, &apix.Error{
		Status: 500, Reason: ReasonAssetURLMissing, Detail: "Essential release information (download URL) missing",
	}
}

// releasesError maps a release-list failure. Only "unavailable" is known; anything else is
// the request's own end (cancelled, past its deadline) and is left to the shell.
func releasesError(err error) error {
	if errors.Is(err, ErrReleasesUnavailable) {
		return unavailable()
	}
	return err
}

// firmwareWire is FirmwareVersionResponse.
type firmwareWire struct {
	Version           *string  `json:"version"`
	MinVersion        *string  `json:"min_version"`
	MinAppVersion     *string  `json:"min_app_version"`
	MinAppVersionCode *string  `json:"min_app_version_code"`
	ZipURL            string   `json:"zip_url"`
	Draft             bool     `json:"draft"`
	Steps             []string `json:"ota_update_steps"`
	LegacySecureDFU   bool     `json:"is_legacy_secure_dfu"`
	// Changelog is a list when the release has one, else the empty string.
	Changelog any `json:"changelog"`
}

func nullable(t rules.Text) *string {
	if !t.Set {
		return nil
	}
	return &t.Value
}

func encodeFirmware(offer rules.Offer) apix.Output {
	wire := firmwareWire{
		Version: nullable(offer.Version), MinVersion: nullable(offer.MinVersion),
		MinAppVersion: nullable(offer.MinAppVersion), MinAppVersionCode: nullable(offer.MinAppVersionCode),
		ZipURL: offer.URL, Steps: offer.Steps, LegacySecureDFU: offer.LegacySecureDFU, Changelog: "",
	}
	if wire.Steps == nil {
		wire.Steps = []string{}
	}
	if offer.HasChangelog {
		changelog := offer.Changelog
		if changelog == nil {
			changelog = []string{}
		}
		wire.Changelog = changelog
	}
	return apix.Output{Body: wire}
}
