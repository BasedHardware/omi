package appscatalog

import (
	"context"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// clientBuild is the client's platform and build, from its request headers.
type clientBuild struct{ platform, build string }

// The decoded requests.
type (
	listRequest struct {
		reviews bool
		client  clientBuild
	}
	catalogRequest struct {
		capability, category string
		offset, limit        int
		reviews              bool
	}
	groupedRequest struct {
		capability string
		reviews    bool
	}
)

// appList is a flat v1 list.
type appList struct {
	views     []view
	hideLinks bool
	viewer    string
}

// catalogGroup is one group of a grouped catalog response.
type catalogGroup struct {
	capability, category *rules.Option
	data                 []view
	page                 *rules.Page
	count                *int
}

// catalogPage is an AppCatalogResponse.
type catalogPage struct {
	data                 []view
	page                 *rules.Page
	capability, category *rules.Option
	groups               []catalogGroup
	meta                 *catalogMeta
}

type catalogMeta struct {
	capabilities             []rules.Option
	groupCount               int
	limit, offset, totalApps *int
}

// approved serves GET /v1/approved-apps: the public catalog as a flat list.
func (s *Service) approved(ctx context.Context, call apix.Call, request listRequest) (appList, error) {
	views, err := s.publicViews(ctx, call, request.reviews)
	return appList{views: views, viewer: call.AudienceUID(), hideLinks: s.hidesLinks(request.client)}, refused(err)
}

// popular serves GET /v1/apps/popular: the approved popular apps, most installed first.
func (s *Service) popular(ctx context.Context, call apix.Call, request listRequest) (appList, error) {
	snapshot, err := s.ports.Catalog.Popular(ctx, call)
	if err != nil {
		return appList{}, refused(err)
	}
	snapshot.Apps, err = s.current(ctx, call, pointers(snapshot.Apps), nil)
	if err != nil {
		return appList{}, refused(err)
	}
	deleting, err := s.deleting(ctx, call, snapshot.Apps)
	if err != nil {
		return appList{}, refused(err)
	}
	var views []view
	for i := range snapshot.Apps {
		app := &snapshot.Apps[i]
		if rules.Decide(rules.SurfacePopular, facts(app, deleting), rules.Viewer{UID: call.Tenant()}) == rules.Listed {
			v := snapshotView(app, snapshot, true)
			v.owner = call.Tenant() != "" && call.Tenant() == app.owner()
			views = append(views, v)
		}
	}
	views = pick(views, rules.ByInstalls(items(views)))
	return appList{views: views, viewer: call.Tenant(), hideLinks: s.hidesLinks(request.client)}, nil
}

// mine serves GET /v1/apps: the public catalog plus the viewer's own private and
// unapproved apps and the apps a tester was granted, each marked enabled or not.
func (s *Service) mine(ctx context.Context, call apix.Call, request listRequest) (appList, error) {
	snapshot, err := s.ports.Catalog.Public(ctx, call, request.reviews)
	if err != nil {
		return appList{}, refused(err)
	}
	viewer, err := s.viewerSlice(ctx, call)
	if err != nil {
		return appList{}, refused(err)
	}
	hits := userCandidates(snapshot.Apps, viewer)
	var extra []string
	for _, id := range slices.Sorted(maps.Keys(viewer.enabled)) {
		if _, held := snapshot.Installs[id]; !held {
			extra = append(extra, id)
		}
	}
	current, err := s.current(ctx, call, hits, extra)
	if err != nil {
		return appList{}, refused(err)
	}
	deleting, err := s.deleting(ctx, call, current)
	if err != nil {
		return appList{}, refused(err)
	}
	var shown []*App
	for _, app := range pointers(current) {
		who := rules.Viewer{UID: call.Tenant(), Tester: viewer.grant.Is, Granted: viewer.grantedIDs[app.ID]}
		if rules.Decide(rules.SurfaceUser, facts(app, deleting), who) == rules.Listed {
			shown = append(shown, app)
		}
	}
	views, err := s.enrich(ctx, call, shown, snapshot, request.reviews, viewer.enabled)
	if err != nil {
		return appList{}, refused(err)
	}
	if request.reviews {
		views = pick(views, rules.ByWeightedRating(items(views)))
	}
	return appList{views: views, viewer: call.Tenant(), hideLinks: s.hidesLinks(request.client)}, nil
}

// viewerSlice is what the viewer holds beyond the public catalog.
type viewerSlice struct {
	grant        TesterGrant
	grantedIDs   map[string]bool
	own, granted []App
	enabled      map[string]bool
}

func (s *Service) viewerSlice(ctx context.Context, call apix.Call) (viewerSlice, error) {
	var slice viewerSlice
	var err error
	if slice.grant, err = s.ports.Viewer.Tester(ctx, call); err != nil {
		return slice, err
	}
	if slice.own, err = s.ports.Viewer.OwnUnlistedApps(ctx, call); err != nil {
		return slice, err
	}
	slice.grantedIDs = set(slice.grant.Apps)
	if slice.grant.Is && len(slice.grant.Apps) > 0 {
		if slice.granted, err = s.ports.Catalog.ByIDs(ctx, call, slice.grant.Apps); err != nil {
			return slice, err
		}
	}
	ids, err := s.ports.Viewer.Enabled(ctx, call)
	slice.enabled = set(ids)
	return slice, err
}

// userCandidates orders the apps GET /v1/apps may show as Python does: the viewer's private
// apps that are not in the public set, the public set, the viewer's unapproved public apps,
// then granted apps. The first occurrence of an id wins.
func userCandidates(public []App, viewer viewerSlice) []*App {
	inPublic := make(map[string]bool, len(public))
	for i := range public {
		inPublic[public[i].ID] = true
	}
	var ordered []*App
	for i := range viewer.own {
		if app := &viewer.own[i]; app.Private && !inPublic[app.ID] {
			ordered = append(ordered, app)
		}
	}
	for i := range public {
		ordered = append(ordered, &public[i])
	}
	for i := range viewer.own {
		if app := &viewer.own[i]; !app.Private && !app.Approved {
			ordered = append(ordered, app)
		}
	}
	for i := range viewer.granted {
		if app := &viewer.granted[i]; !app.Approved {
			ordered = append(ordered, app)
		}
	}
	seen := make(map[string]bool, len(ordered))
	unique := ordered[:0]
	for _, app := range ordered {
		if !seen[app.ID] {
			seen[app.ID] = true
			unique = append(unique, app)
		}
	}
	return unique
}

// Enabled serves GET /v1/apps/enabled: the ids of the apps the viewer has enabled.
func (s *Service) Enabled(ctx context.Context, call apix.Call, _ struct{}) ([]string, error) {
	ids, err := s.ports.Viewer.Enabled(ctx, call)
	return ids, refused(err)
}

// catalog serves GET /v2/apps: one capability's page, one category's page, or every
// capability group with a page each.
func (s *Service) catalog(ctx context.Context, call apix.Call, request catalogRequest) (catalogPage, error) {
	views, err := s.publicViews(ctx, call, request.reviews)
	if err != nil {
		return catalogPage{}, refused(err)
	}
	all := items(views)
	page := catalogPage{}
	switch {
	case request.capability != "":
		sorted := rules.ByScore(rules.InSection(all, request.capability))
		page.data, page.page = window(views, sorted, request.offset, request.limit, request.capability)
		page.capability = &rules.Option{ID: request.capability, Title: capabilityTitle(request.capability)}
	case request.category != "":
		var in []rules.Item
		for _, it := range all {
			if it.Category == request.category {
				in = append(in, it)
			}
		}
		page.data, page.page = window(views, rules.ByScore(in), request.offset, request.limit, request.category)
		page.category = &rules.Option{ID: request.category, Title: categoryTitle(request.category)}
	default:
		for _, group := range rules.GroupBySection(all) {
			data, paging := window(views, group.Items, request.offset, request.limit, group.Key)
			page.groups = append(page.groups, catalogGroup{
				capability: &rules.Option{ID: group.Key, Title: capabilityTitle(group.Key)}, data: data, page: paging,
			})
		}
		page.meta = &catalogMeta{
			capabilities: rules.Capabilities(), groupCount: len(page.groups), limit: &request.limit, offset: &request.offset,
		}
	}
	return page, nil
}

// window cuts one page out of sorted and describes it.
func window(views []view, sorted []rules.Item, offset, limit int, filter string) ([]view, *rules.Page) {
	from, to := rules.Window(len(sorted), offset, limit)
	page := rules.Paginate(len(sorted), offset, limit, filter)
	return pick(views, sorted[from:to]), &page
}

// grouped serves GET /v2/apps/capability/{capability_id}/grouped: one capability's apps
// grouped by master category.
func (s *Service) grouped(ctx context.Context, call apix.Call, request groupedRequest) (catalogPage, error) {
	views, err := s.publicViews(ctx, call, request.reviews)
	if err != nil {
		return catalogPage{}, refused(err)
	}
	in := rules.InSection(items(views), request.capability)
	page := catalogPage{
		capability: &rules.Option{ID: request.capability, Title: capabilityTitle(request.capability)},
	}
	for _, group := range rules.GroupByMasterCategory(in, request.capability) {
		count := len(group.Items)
		page.groups = append(page.groups, catalogGroup{
			category: &rules.Option{ID: group.Key, Title: masterCategoryTitle(request.capability, group.Key)},
			data:     pick(views, group.Items), count: &count,
		})
	}
	total := len(in)
	page.meta = &catalogMeta{groupCount: len(page.groups), totalApps: &total}
	return page, nil
}

func capabilityTitle(id string) string {
	for _, capability := range rules.Capabilities() {
		if capability.ID == id {
			return capability.Title
		}
	}
	return rules.CapabilityTitle(id)
}

func masterCategoryTitle(capability, id string) string {
	for _, category := range rules.MasterCategories(capability) {
		if category.ID == id {
			return category.Title
		}
	}
	return id
}
