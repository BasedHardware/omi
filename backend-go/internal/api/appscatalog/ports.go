package appscatalog

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The refusals a port can give besides a store fault.
var (
	// ErrCacheUnavailable is the shared catalog cache failing to answer. The catalog is then
	// not loaded from Firestore: an outage must not turn every request into a full scan.
	ErrCacheUnavailable = errors.New("appscatalog: the catalog cache is unavailable")
	// ErrSignalsUnavailable is a counter, review or per-user Redis read failing.
	ErrSignalsUnavailable = errors.New("appscatalog: counters are unavailable")
)

// Catalog reads marketplace apps. They are not tenant data: every viewer shares them.
// Records the wire model refuses are left out.
type Catalog interface {
	// Public returns the approved public set with install counters and, when withReviews,
	// review aggregates. It returns ErrCacheUnavailable when the shared cache cannot be read.
	Public(ctx context.Context, call apix.Call, withReviews bool) (Snapshot, error)
	// Popular returns the approved popular set with counters and review aggregates.
	Popular(ctx context.Context, call apix.Call) (Snapshot, error)
	// ByID returns one app with its detail fields, uncached. found is false when it is
	// absent or the wire model refuses it.
	ByID(ctx context.Context, call apix.Call, id string) (app App, found bool, err error)
	// ByIDs returns the named apps that exist, in document id order.
	ByIDs(ctx context.Context, call apix.Call, ids []string) ([]App, error)
}

// Viewer reads what belongs to the authenticated viewer. Every method acts for
// call.Tenant() only.
type Viewer interface {
	// Enabled returns the ids of the apps the viewer has enabled.
	Enabled(ctx context.Context, call apix.Call) ([]string, error)
	// OwnApps returns every app the viewer created, in document id order.
	OwnApps(ctx context.Context, call apix.Call) ([]App, error)
	// OwnUnlistedApps reads the private and unapproved public additions to the v1 list.
	OwnUnlistedApps(ctx context.Context, call apix.Call) ([]App, error)
	// Tester returns the viewer's tester document.
	Tester(ctx context.Context, call apix.Call) (TesterGrant, error)
	// Access returns the saved install grant, or nil when no grant exists.
	Access(ctx context.Context, call apix.Call, appID string) ([]string, error)
	// Paid reports whether the viewer holds a paid app.
	Paid(ctx context.Context, call apix.Call, appID string) (bool, error)
}

// Signals reads the counters and reviews kept beside the apps.
type Signals interface {
	// Installs returns each app's install counter, floored at zero.
	Installs(ctx context.Context, call apix.Call, ids []string) (map[string]int64, error)
	// Reviews returns each app's stored reviews in stored order.
	Reviews(ctx context.Context, call apix.Call, ids []string) (map[string][]rules.ReviewEntry, error)
	// Usage returns a public app's usage counters.
	Usage(ctx context.Context, call apix.Call, appID string) (Usage, error)
}

// Creators answers whether an app's creator is being deleted.
type Creators interface {
	CurrentDeleting(ctx context.Context, call apix.Call, uids []string) (map[string]bool, error)
	// Deleting returns, for each uid, whether its account-deletion marker blocks access. A
	// marker that could not be read is reported as blocking: the creator's apps are hidden.
	Deleting(ctx context.Context, call apix.Call, uids []string) (map[string]bool, error)
}

// Ports is everything the unit needs from outside.
type Ports struct {
	Catalog  Catalog
	Viewer   Viewer
	Signals  Signals
	Creators Creators
	Config   Config
}
