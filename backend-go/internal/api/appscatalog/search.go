package appscatalog

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// searchRequest is a decoded GET /v2/apps/search. A nil pointer is a parameter the client
// did not send; the response echoes it as null.
type searchRequest struct {
	query, category, capability, sort *string
	rating                            *float64
	mine, installed                   *bool
	offset, limit                     int
}

// searchPage is an AppSearchResponse.
type searchPage struct {
	data    []view
	page    rules.Page
	request searchRequest
}

func text(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

// search serves GET /v2/apps/search: the candidate set the flags name, filtered by
// category, capability, the visibility rule, the query and a minimum rating, then sorted
// and paged.
func (s *Service) search(ctx context.Context, call apix.Call, request searchRequest) (searchPage, error) {
	ids, err := s.ports.Viewer.Enabled(ctx, call)
	if err != nil {
		return searchPage{}, refused(err)
	}
	enabled := set(ids)
	surface := rules.SearchSurface(truthy(request.mine), truthy(request.installed), len(ids))
	query, hasQuery := rules.NormalizeQuery(text(request.query))
	allRatings := !hasQuery && text(request.category) == "" && text(request.capability) == ""
	candidates, snapshot, err := s.searchCandidates(ctx, call, surface, ids, allRatings)
	if err != nil {
		return searchPage{}, refused(err)
	}
	// Filter the request-owned pointer slice before reading creator markers.
	// A broad cached catalog can contain thousands of unrelated creators.
	installedOnly := surface == rules.SurfaceSearchInstalledMany ||
		(surface == rules.SurfaceSearchMineInstalled && len(ids) > rules.InstalledByIDLimit)
	candidates = slices.DeleteFunc(candidates, func(app *App) bool {
		if installedOnly && !enabled[app.ID] || !searchFilter(app, request) {
			return true
		}
		return hasQuery && !rules.Matches(rules.Item{Name: app.Name, Description: app.Description}, query)
	})
	deleting, err := s.deleting(ctx, call, candidateApps(candidates))
	if err != nil {
		return searchPage{}, refused(err)
	}
	var matched []*App
	for _, app := range candidates {
		who := rules.Viewer{UID: call.Tenant(), Enabled: enabled[app.ID]}
		if rules.Decide(surface, facts(app, deleting), who) == rules.Listed {
			matched = append(matched, app)
		}
	}
	views, err := s.enrich(ctx, call, matched, snapshot, true, enabled)
	if err != nil {
		return searchPage{}, refused(err)
	}
	found := items(views)
	if request.rating != nil {
		found = slices.DeleteFunc(found, func(it rules.Item) bool { return !rules.MeetsRating(it, *request.rating) })
	}
	sorted := rules.SortSearch(found, rules.ParseSort(text(request.sort)), query)
	from, to := rules.Window(len(sorted), request.offset, request.limit)
	return searchPage{
		data: pick(views, sorted[from:to]), page: rules.Paginate(len(sorted), request.offset, request.limit, ""),
		request: request,
	}, nil
}

// searchFilter applies the category and capability parameters; an empty one filters nothing.
func searchFilter(app *App, request searchRequest) bool {
	if category := text(request.category); category != "" && app.Category != category {
		return false
	}
	if capability := text(request.capability); capability != "" && !app.has(capability) {
		return false
	}
	return true
}

func candidateApps(candidates []*App) []App {
	apps := make([]App, 0, len(candidates))
	for _, app := range candidates {
		apps = append(apps, *app)
	}
	return apps
}

// searchCandidates reads the set a search surface starts from. The snapshot is returned
// when the set came from it, so its counters are reused.
func (s *Service) searchCandidates(ctx context.Context, call apix.Call, surface rules.Surface, enabled []string, allRatings bool) ([]*App, Snapshot, error) {
	switch surface {
	case rules.SurfaceSearchMine, rules.SurfaceSearchMineInstalled:
		own, err := s.ports.Viewer.OwnApps(ctx, call)
		return pointers(own), Snapshot{}, err
	case rules.SurfaceSearchInstalled:
		if len(enabled) == 0 {
			return nil, Snapshot{}, nil
		}
		apps, err := s.ports.Catalog.ByIDs(ctx, call, enabled)
		return pointers(apps), Snapshot{}, err
	case rules.SurfaceSearchInstalledMany:
		snapshot, err := s.ports.Catalog.Public(ctx, call, allRatings)
		if err != nil {
			return nil, snapshot, err
		}
		own, err := s.ports.Viewer.OwnApps(ctx, call)
		return union(snapshot.Apps, own), snapshot, err
	case rules.SurfaceSearchPublic:
		snapshot, err := s.ports.Catalog.Public(ctx, call, allRatings)
		return pointers(snapshot.Apps), snapshot, err
	case rules.SurfacePublic, rules.SurfacePopular, rules.SurfaceUser, rules.SurfaceDetail:
	}
	return nil, Snapshot{}, nil
}

func pointers(apps []App) []*App {
	out := make([]*App, len(apps))
	for i := range apps {
		out[i] = &apps[i]
	}
	return out
}

// union is the snapshot's apps followed by the extra apps it does not hold.
func union(snapshot, extra []App) []*App {
	out := pointers(snapshot)
	held := make(map[string]bool, len(snapshot))
	for i := range snapshot {
		held[snapshot[i].ID] = true
	}
	for i := range extra {
		if !held[extra[i].ID] {
			out = append(out, &extra[i])
		}
	}
	return out
}
