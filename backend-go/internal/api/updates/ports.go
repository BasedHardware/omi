package updates

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Feed is one release list. The set is closed.
type Feed uint8

// The feeds.
const (
	// FeedFirmware holds the firmware releases of every device.
	FeedFirmware Feed = iota + 1
	// FeedDesktop holds the desktop releases of every platform.
	FeedDesktop
)

// Feeds lists every Feed value.
func Feeds() []Feed { return []Feed{FeedFirmware, FeedDesktop} }

// ErrReleasesUnavailable is what Releases.Load returns when the list could not be refreshed
// and no last-known-good copy exists. It is not "no releases".
var ErrReleasesUnavailable = errors.New("updates: release list unavailable")

// ReleaseList is a release list and where it came from.
type ReleaseList struct {
	Releases []rules.Release
	// Source is ListFresh, ListLastGood or ListEmpty; never ListUnavailable, which is
	// ErrReleasesUnavailable.
	Source rules.ListSource
}

// Releases reads the release lists. The adapter owns the cache and the refresh from GitHub.
type Releases interface {
	// Load returns a feed's releases, or ErrReleasesUnavailable.
	Load(ctx context.Context, call apix.Call, feed Feed) (ReleaseList, error)
	// ClearDesktop removes the live copies of the desktop list and of every channel pointer,
	// keeping the last-known-good ones.
	ClearDesktop(ctx context.Context, call apix.Call) error
}

// PointerLookup is what is known about one macOS channel pointer.
type PointerLookup struct {
	// Found says Release is valid and may be served; Source says where it was read.
	Found   bool
	Release rules.PointerRelease
	Source  rules.Source
	// Miss says why there is none, when Found is false.
	Miss rules.Miss
}

// Pointers resolves a macOS channel pointer: live cache, then the pointer and its manifest
// in the document store, then the validated last-known-good copy.
type Pointers interface {
	Resolve(ctx context.Context, call apix.Call, channel rules.Channel) PointerLookup
}

// Previews reads published desktop previews.
type Previews interface {
	// Current returns the preview a slug points at now.
	Current(ctx context.Context, call apix.Call, slug string) (manifest rules.PreviewManifest, found bool, err error)
	// Immutable returns one published preview artifact.
	Immutable(ctx context.Context, call apix.Call, slug, sourceSHA string) (manifest rules.PreviewManifest, found bool, err error)
}

// Policies reads the update policy document.
type Policies interface {
	// Document returns the raw policy document. An error means it could not be read; the
	// handler then serves the default policy, as Python does.
	Document(ctx context.Context, call apix.Call) (doc map[string]any, exists bool, err error)
}

// Notices reads the maintenance notice from the flag store.
type Notices interface {
	// Current returns the notice now configured, or nil.
	Current(ctx context.Context, call apix.Call) *rules.Notice
}

// PointerMode says whether channel pointers are consulted. The set is closed.
type PointerMode uint8

// The modes. They are DESKTOP_UPDATE_POINTERS_MODE's two meanings.
const (
	// PointersPrimary reads pointers first and falls back to the legacy scan per channel.
	PointersPrimary PointerMode = iota + 1
	// PointersLegacy is the documented rollback: the legacy scan only.
	PointersLegacy
)

// PointerModes lists every PointerMode value.
func PointerModes() []PointerMode { return []PointerMode{PointersPrimary, PointersLegacy} }

// Ports is everything the unit needs from outside.
type Ports struct {
	Registry         Registry
	Beta             BetaRegistry
	Evidence         Evidence
	PreviewKey       string
	BetaPromotionKey string
	Releases         Releases
	Pointers         Pointers
	Previews         Previews
	Policies         Policies
	Notices          Notices
	Clock            clock.Clock
	// Mode is typed configuration, read once by the binary.
	Mode PointerMode
}

func (p Ports) validate() error {
	if p.Registry == nil || p.Beta == nil || p.Evidence == nil || p.Releases == nil || p.Pointers == nil || p.Previews == nil || p.Policies == nil || p.Notices == nil || p.Clock == nil {
		return errors.New("updates: every port and a clock are required")
	}
	if p.Mode != PointersPrimary && p.Mode != PointersLegacy {
		return errors.New("updates: a pointer mode is required")
	}
	return nil
}
