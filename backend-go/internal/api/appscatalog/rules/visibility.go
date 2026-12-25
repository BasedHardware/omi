// Package rules holds the apps catalog's decisions as pure functions: who may see an app on
// which surface, which section an app belongs to, how lists are ranked, matched and paged,
// and the text forms the Python wire uses. Nothing here reads a clock, a store or a request.
package rules

// Surface is a place an app can be shown. The set is closed: a new list or detail view adds
// a value here and a case to Decide, and nowhere else decides visibility.
type Surface uint8

// The surfaces.
const (
	// SurfacePublic is the anonymous catalog: GET /v2/apps, the grouped capability view and
	// GET /v1/approved-apps.
	SurfacePublic Surface = iota + 1
	// SurfacePopular is GET /v1/apps/popular.
	SurfacePopular
	// SurfaceUser is GET /v1/apps: the public catalog plus the viewer's own and granted apps.
	SurfaceUser
	// SurfaceSearchPublic is GET /v2/apps/search with neither my_apps nor installed_apps.
	SurfaceSearchPublic
	// SurfaceSearchMine is search with my_apps.
	SurfaceSearchMine
	// SurfaceSearchMineInstalled is search with my_apps and installed_apps.
	SurfaceSearchMineInstalled
	// SurfaceSearchInstalled is search with installed_apps and at most InstalledByIDLimit
	// enabled apps.
	SurfaceSearchInstalled
	// SurfaceSearchInstalledMany is search with installed_apps and more enabled apps than
	// InstalledByIDLimit.
	SurfaceSearchInstalledMany
	// SurfaceDetail is GET /v1/apps/{app_id}.
	SurfaceDetail
)

// Surfaces returns every surface.
func Surfaces() []Surface {
	return []Surface{
		SurfacePublic, SurfacePopular, SurfaceUser, SurfaceSearchPublic, SurfaceSearchMine,
		SurfaceSearchMineInstalled, SurfaceSearchInstalled, SurfaceSearchInstalledMany, SurfaceDetail,
	}
}

// InstalledByIDLimit is the most enabled ids the installed search looks up by id; above it
// the search starts from the public set and the viewer's own apps.
const InstalledByIDLimit = 30

// Verdict is what a surface does with an app for a viewer. The set is closed.
type Verdict uint8

// The verdicts. NotFound and Forbidden are given only by SurfaceDetail.
const (
	// Hidden is an app a list leaves out.
	Hidden Verdict = iota + 1
	// Listed is an app the surface shows.
	Listed
	// NotFound is a detail request answered as if the app did not exist.
	NotFound
	// Forbidden is a detail request for a private app the viewer may know exists.
	Forbidden
)

// Facts are the stored properties of an app that visibility depends on.
type Facts struct {
	// Owner is the creator's uid; "" when the document has none.
	Owner string
	// Approved, Private, Disabled and Popular are the document's flags.
	Approved, Private, Disabled, Popular bool
	// Persona is true for an app with the persona capability.
	Persona bool
	// MCP is true for an app whose integration names an MCP server.
	MCP bool
	// CreatorDeleting is true when the creator's account-deletion marker blocks access, or
	// could not be read.
	CreatorDeleting bool
}

// Viewer is who is looking and what they hold for this app.
type Viewer struct {
	// UID is the authenticated viewer; "" for an anonymous request.
	UID string
	// Tester is true when the viewer has a tester document.
	Tester bool
	// Granted is true when the viewer's tester document names this app.
	Granted bool
	// Enabled is true when the viewer has enabled this app.
	Enabled bool
}

func (f Facts) public() bool { return f.Approved && !f.Private }

func (f Facts) ownedBy(v Viewer) bool { return v.UID != "" && f.Owner == v.UID }

// Decide is the one place that says whether an app is visible. An app whose creator is being
// deleted is visible nowhere.
func Decide(surface Surface, f Facts, v Viewer) Verdict {
	if f.CreatorDeleting {
		return hiddenOn(surface)
	}
	switch surface {
	case SurfacePublic:
		return listed(f.public() && !f.Disabled && !f.Persona)
	case SurfacePopular:
		return listed(f.Approved && f.Popular && !f.Private && !f.Persona)
	case SurfaceUser:
		return listed(!f.Disabled && userListed(f, v))
	case SurfaceSearchPublic:
		return listed(f.public() && !f.Persona)
	case SurfaceSearchMine:
		return listed(f.ownedBy(v) && !f.Persona)
	case SurfaceSearchMineInstalled:
		return listed(f.ownedBy(v))
	case SurfaceSearchInstalled:
		return listed(v.Enabled && (f.ownedBy(v) || !f.MCP || f.public()))
	case SurfaceSearchInstalledMany:
		return listed(v.Enabled && (f.ownedBy(v) || f.public()))
	case SurfaceDetail:
		return detail(f, v)
	}
	return Hidden
}

func hiddenOn(surface Surface) Verdict {
	if surface == SurfaceDetail {
		return NotFound
	}
	return Hidden
}

func listed(yes bool) Verdict {
	if yes {
		return Listed
	}
	return Hidden
}

// userListed is the union GET /v1/apps shows: the public catalog, the viewer's own private
// and unapproved apps, and the unapproved apps a tester was granted that are not MCP
// connections.
func userListed(f Facts, v Viewer) bool {
	switch {
	case f.public():
		return true
	case f.ownedBy(v):
		return f.Private || !f.Approved
	default:
		return !f.Approved && v.Granted && !f.MCP
	}
}

// detail decides a detail request. The owner always sees their app. An MCP connection is
// available to others only when approved and public; any other app when public, or to a
// tester. An available app that is unapproved is still not found for a non-owner, and a
// private one is forbidden.
func detail(f Facts, v Viewer) Verdict {
	if f.ownedBy(v) {
		return Listed
	}
	available := !f.Private || v.Tester
	if f.MCP {
		available = f.public()
	}
	switch {
	case !available, !f.Approved:
		return NotFound
	case f.Private:
		return Forbidden
	default:
		return Listed
	}
}

// DetailNeedsTester reports whether the detail decision depends on the viewer being a
// tester, so the tester document is read only then.
func DetailNeedsTester(f Facts, v Viewer) bool {
	return !f.CreatorDeleting && !f.ownedBy(v) && !f.MCP && f.Private
}

// SearchSurface picks the search surface from the request's flags and how many apps the
// viewer has enabled. my_apps wins over installed_apps for the candidate set.
func SearchSurface(mine, installed bool, enabled int) Surface {
	switch {
	case mine && installed:
		return SurfaceSearchMineInstalled
	case mine:
		return SurfaceSearchMine
	case installed && enabled > InstalledByIDLimit:
		return SurfaceSearchInstalledMany
	case installed:
		return SurfaceSearchInstalled
	default:
		return SurfaceSearchPublic
	}
}
