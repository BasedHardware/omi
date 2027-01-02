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
	candidates, snapshot, err := s.searchCandidates(ctx, call, surface, ids)
	if err != nil {
		return searchPage{}, refused(err)
	}
	// Filter the request-owned pointer slice before reading creator markers.
	// A broad cached catalog can contain thousands of unrelated creators.
	query, hasQuery := rules.NormalizeQuery(text(request.query))
	candidates = slices.DeleteFunc(candidates, func(app *App) bool {
		if !searchFilter(app, request) {
			return true
		}
		return hasQuery && !rules.Matches(rules.Item{Name: app.Name, Description: app.Description}, query)
	})
	candidates, granted, err := s.resolveSearchVisibility(ctx, call, surface, candidates)
	if err != nil {
		return searchPage{}, refused(err)
	}
	deleting, err := s.deleting(ctx, call, candidateApps(candidates))
	if err != nil {
		return searchPage{}, refused(err)
	}
	var matched []*App
	for _, app := range candidates {
		if !searchFilter(app, request) || hasQuery && !rules.Matches(rules.Item{Name: app.Name, Description: app.Description}, query) {
			continue
		}
		who := rules.Viewer{UID: call.Tenant(), Granted: granted[app.ID], Enabled: enabled[app.ID]}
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

func needsTesterLookup(tenant string, candidates []*App) bool {
	for _, app := range candidates {
		if app.owner() != tenant && (app.Private || !app.Approved) {
			return true
		}
	}
	return false
}

func (s *Service) resolveSearchVisibility(ctx context.Context, call apix.Call, surface rules.Surface, candidates []*App) ([]*App, map[string]bool, error) {
	if surface == rules.SurfaceSearchPublic {
		current, err := s.current(ctx, call, candidates, nil)
		if err != nil {
			return nil, nil, err
		}
		return pointers(current), nil, nil
	}
	if surface != rules.SurfaceSearchInstalled && surface != rules.SurfaceSearchInstalledMany {
		return candidates, nil, nil
	}
	if !needsTesterLookup(call.Tenant(), candidates) {
		return candidates, nil, nil
	}
	grant, err := s.ports.Viewer.Tester(ctx, call)
	if err != nil {
		return nil, nil, err
	}
	if !grant.Is || len(grant.Apps) == 0 {
		return candidates, nil, nil
	}
	return candidates, set(grant.Apps), nil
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
func (s *Service) searchCandidates(ctx context.Context, call apix.Call, surface rules.Surface, enabled []string) ([]*App, Snapshot, error) {
	switch surface {
	case rules.SurfaceSearchMine, rules.SurfaceSearchMineInstalled:
		own, err := s.ports.Viewer.OwnApps(ctx, call)
		return pointers(own), Snapshot{}, err
	case rules.SurfaceSearchInstalled, rules.SurfaceSearchInstalledMany:
		if len(enabled) == 0 {
			return nil, Snapshot{}, nil
		}
		apps, err := s.current(ctx, call, nil, enabled)
		return pointers(apps), Snapshot{}, err
	case rules.SurfaceSearchPublic:
		snapshot, err := s.ports.Catalog.Public(ctx, call, true)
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
