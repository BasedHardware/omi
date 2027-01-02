package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

const (
	owner = "uid-test-owner"
	other = "uid-test-other"
)

func publicApp() rules.Facts { return rules.Facts{Owner: owner, Approved: true} }

func privateApp() rules.Facts { return rules.Facts{Owner: owner, Private: true} }

func TestDecideListsByTheSurfaceRule(t *testing.T) {
	t.Parallel()
	anonymous, stranger, creator := rules.Viewer{}, rules.Viewer{UID: other}, rules.Viewer{UID: owner}
	mcp := func(f rules.Facts) rules.Facts { f.MCP = true; return f }
	cases := []struct {
		name    string
		surface rules.Surface
		app     rules.Facts
		viewer  rules.Viewer
		want    rules.Verdict
	}{
		{"an approved public app is in the public catalog", rules.SurfacePublic, publicApp(), anonymous, rules.Listed},
		{"a private app is never in the public catalog", rules.SurfacePublic, rules.Facts{Owner: owner, Approved: true, Private: true}, anonymous, rules.Hidden},
		{"an unapproved app is never in the public catalog", rules.SurfacePublic, rules.Facts{Owner: owner}, anonymous, rules.Hidden},
		{"a disabled app is not in the public catalog", rules.SurfacePublic, rules.Facts{Owner: owner, Approved: true, Disabled: true}, anonymous, rules.Hidden},
		{"a persona is not in the public catalog", rules.SurfacePublic, rules.Facts{Owner: owner, Approved: true, Persona: true}, anonymous, rules.Hidden},
		{"an app whose creator is being deleted is not in the public catalog", rules.SurfacePublic, rules.Facts{Owner: owner, Approved: true, CreatorDeleting: true}, anonymous, rules.Hidden},

		{"an approved popular app is in the popular list", rules.SurfacePopular, rules.Facts{Owner: owner, Approved: true, Popular: true}, stranger, rules.Listed},
		{"an app that is not popular is not in the popular list", rules.SurfacePopular, publicApp(), stranger, rules.Hidden},
		{"a disabled popular app is hidden", rules.SurfacePopular, rules.Facts{Owner: owner, Approved: true, Popular: true, Disabled: true}, stranger, rules.Hidden},
		{"a popular persona is not in the popular list", rules.SurfacePopular, rules.Facts{Owner: owner, Approved: true, Popular: true, Persona: true}, stranger, rules.Hidden},

		{"the user list shows the public catalog", rules.SurfaceUser, publicApp(), stranger, rules.Listed},
		{"the user list shows the viewer's own private app", rules.SurfaceUser, privateApp(), creator, rules.Listed},
		{"the user list hides another user's private app", rules.SurfaceUser, privateApp(), stranger, rules.Hidden},
		{"the user list shows the viewer's own unapproved public app", rules.SurfaceUser, rules.Facts{Owner: owner}, creator, rules.Listed},
		{"the user list hides another user's unapproved public app", rules.SurfaceUser, rules.Facts{Owner: owner}, stranger, rules.Hidden},
		{"a tester sees an unapproved app they were granted", rules.SurfaceUser, rules.Facts{Owner: owner}, rules.Viewer{UID: other, Tester: true, Granted: true}, rules.Listed},
		{"a tester does not see an unapproved app they were not granted", rules.SurfaceUser, rules.Facts{Owner: owner}, rules.Viewer{UID: other, Tester: true}, rules.Hidden},
		{"a tester grant does not show an MCP connection", rules.SurfaceUser, mcp(rules.Facts{Owner: owner}), rules.Viewer{UID: other, Tester: true, Granted: true}, rules.Hidden},
		{"a tester grant does not show an approved private app", rules.SurfaceUser, rules.Facts{Owner: owner, Approved: true, Private: true}, rules.Viewer{UID: other, Tester: true, Granted: true}, rules.Hidden},
		{"the user list hides a disabled app, even the viewer's own", rules.SurfaceUser, rules.Facts{Owner: owner, Private: true, Disabled: true}, creator, rules.Hidden},
		{"the user list keeps a persona", rules.SurfaceUser, rules.Facts{Owner: owner, Approved: true, Persona: true}, stranger, rules.Listed},

		{"public search shows an approved public app", rules.SurfaceSearchPublic, publicApp(), stranger, rules.Listed},
		{"public search hides a private app", rules.SurfaceSearchPublic, rules.Facts{Owner: owner, Approved: true, Private: true}, stranger, rules.Hidden},
		{"public search hides a persona", rules.SurfaceSearchPublic, rules.Facts{Owner: owner, Approved: true, Persona: true}, stranger, rules.Hidden},
		{"public search excludes a disabled app", rules.SurfaceSearchPublic, rules.Facts{Owner: owner, Approved: true, Disabled: true}, stranger, rules.Hidden},
		{"my-apps search shows the viewer's private app", rules.SurfaceSearchMine, privateApp(), creator, rules.Listed},
		{"my-apps search hides anyone else's app", rules.SurfaceSearchMine, publicApp(), stranger, rules.Hidden},
		{"my-apps search hides the viewer's persona", rules.SurfaceSearchMine, rules.Facts{Owner: owner, Persona: true}, creator, rules.Hidden},
		{"my-apps search with installed keeps the viewer's persona", rules.SurfaceSearchMineInstalled, rules.Facts{Owner: owner, Persona: true}, creator, rules.Listed},
		{"installed search shows an enabled app", rules.SurfaceSearchInstalled, publicApp(), rules.Viewer{UID: other, Enabled: true}, rules.Listed},
		{"installed search hides an app that is not enabled", rules.SurfaceSearchInstalled, publicApp(), stranger, rules.Hidden},
		{"installed search hides an unapproved app", rules.SurfaceSearchInstalled, rules.Facts{Owner: owner}, rules.Viewer{UID: other, Enabled: true}, rules.Hidden},
		{"installed search keeps an enabled persona", rules.SurfaceSearchInstalled, rules.Facts{Owner: owner, Persona: true, Approved: true}, rules.Viewer{UID: other, Enabled: true}, rules.Listed},
		{"installed search hides an enabled MCP connection that is not public", rules.SurfaceSearchInstalled, mcp(privateApp()), rules.Viewer{UID: other, Enabled: true}, rules.Hidden},
		{"installed search shows the viewer's own enabled MCP connection", rules.SurfaceSearchInstalled, mcp(privateApp()), rules.Viewer{UID: owner, Enabled: true}, rules.Listed},
		{"installed search above the id limit shows only public or own apps", rules.SurfaceSearchInstalledMany, privateApp(), rules.Viewer{UID: other, Enabled: true}, rules.Hidden},
		{"installed search above the id limit shows an enabled public app", rules.SurfaceSearchInstalledMany, publicApp(), rules.Viewer{UID: other, Enabled: true}, rules.Listed},
		{"installed search hides a restricted app for an unlisted tester", rules.SurfaceSearchInstalled, privateApp(), rules.Viewer{UID: other, Tester: true, Enabled: true}, rules.Hidden},
		{"installed search shows a restricted app for a granted tester", rules.SurfaceSearchInstalled, privateApp(), rules.Viewer{UID: other, Tester: true, Granted: true, Enabled: true}, rules.Listed},
		{"installed search above the id limit hides a restricted app for an unlisted tester", rules.SurfaceSearchInstalledMany, privateApp(), rules.Viewer{UID: other, Tester: true, Enabled: true}, rules.Hidden},
		{"installed search above the id limit shows a restricted app for a granted tester", rules.SurfaceSearchInstalledMany, privateApp(), rules.Viewer{UID: other, Tester: true, Granted: true, Enabled: true}, rules.Listed},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Decide(c.surface, c.app, c.viewer); got != c.want {
				t.Fatalf("Decide = %v, want %v", got, c.want)
			}
		})
	}
}

func TestDecideDetailAnswersNotFoundOrListed(t *testing.T) {
	t.Parallel()
	tester := rules.Viewer{UID: other, Tester: true}
	cases := []struct {
		name   string
		app    rules.Facts
		viewer rules.Viewer
		want   rules.Verdict
	}{
		{"anyone signed in sees an approved public app", publicApp(), rules.Viewer{UID: other}, rules.Listed},
		{"the owner sees their private app", privateApp(), rules.Viewer{UID: owner}, rules.Listed},
		{"the owner sees their unapproved app", rules.Facts{Owner: owner}, rules.Viewer{UID: owner}, rules.Listed},
		{"another user's private app does not exist for a guesser", privateApp(), rules.Viewer{UID: other}, rules.NotFound},
		{"an approved private app does not exist for a guesser", rules.Facts{Owner: owner, Approved: true, Private: true}, rules.Viewer{UID: other}, rules.NotFound},
		{"an unapproved public app does not exist for another user", rules.Facts{Owner: owner}, rules.Viewer{UID: other}, rules.NotFound},
		{"a tester is refused an approved private app", rules.Facts{Owner: owner, Approved: true, Private: true}, tester, rules.NotFound},
		{"a tester does not find an unapproved private app", privateApp(), tester, rules.NotFound},
		{"a private MCP connection does not exist even for a tester", rules.Facts{Owner: owner, Approved: true, Private: true, MCP: true}, tester, rules.NotFound},
		{"an unapproved MCP connection does not exist for another user", rules.Facts{Owner: owner, MCP: true}, rules.Viewer{UID: other}, rules.NotFound},
		{"an app whose creator is being deleted does not exist, even for the creator", rules.Facts{Owner: owner, Approved: true, CreatorDeleting: true}, rules.Viewer{UID: owner}, rules.NotFound},
		{"an app with no owner is not owned by an anonymous viewer", rules.Facts{Private: true}, rules.Viewer{}, rules.NotFound},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Decide(rules.SurfaceDetail, c.app, c.viewer); got != c.want {
				t.Fatalf("Decide = %v, want %v", got, c.want)
			}
		})
	}
}

// A private app is shown on no surface to a viewer who does not own it and holds no grant,
// whatever its other flags are.
func TestDecideNeverShowsAPrivateAppToAStranger(t *testing.T) {
	t.Parallel()
	for _, surface := range rules.Surfaces() {
		for bits := range 32 {
			app := rules.Facts{
				Owner: owner, Private: true, Approved: bits&1 != 0, Disabled: bits&2 != 0, Popular: bits&4 != 0,
				Persona: bits&8 != 0, MCP: bits&16 != 0,
			}
			if got := rules.Decide(surface, app, rules.Viewer{UID: other}); got == rules.Listed {
				t.Fatalf("surface %d lists private app %+v to a stranger", surface, app)
			}
		}
	}
}

func TestDecidePopularNeverListsAPrivateApp(t *testing.T) {
	t.Parallel()
	app := rules.Facts{Owner: owner, Approved: true, Popular: true, Private: true}
	for _, viewer := range []rules.Viewer{{UID: other}, {UID: other, Tester: true, Granted: true}, {UID: owner}} {
		if got := rules.Decide(rules.SurfacePopular, app, viewer); got != rules.Hidden {
			t.Fatalf("popular lists a private app to %+v", viewer)
		}
	}
}

func TestSearchSurfacePrefersMineThenCountsEnabled(t *testing.T) {
	t.Parallel()
	cases := []struct {
		mine, installed bool
		enabled         int
		want            rules.Surface
	}{
		{false, false, 0, rules.SurfaceSearchPublic},
		{true, false, 0, rules.SurfaceSearchMine},
		{true, true, 40, rules.SurfaceSearchMineInstalled},
		{false, true, rules.InstalledByIDLimit, rules.SurfaceSearchInstalled},
		{false, true, rules.InstalledByIDLimit + 1, rules.SurfaceSearchInstalledMany},
	}
	for _, c := range cases {
		if got := rules.SearchSurface(c.mine, c.installed, c.enabled); got != c.want {
			t.Fatalf("SearchSurface(%v, %v, %d) = %d, want %d", c.mine, c.installed, c.enabled, got, c.want)
		}
	}
}
