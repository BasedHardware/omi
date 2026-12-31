package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Service is the unit's handlers: each gathers facts through ports, asks the rules, and
// returns a value for the wire or a refusal.
type Service struct{ ports Ports }

// New returns the unit's handlers over its ports.
func New(ports Ports) *Service { return &Service{ports: ports} }

// view is one app as one request serves it: the shared record plus this request's facts.
type view struct {
	app      *App
	owner    bool
	installs int64
	// rated is true when rating replaces the stored aggregate.
	rated  bool
	rating Rating
	// viewed is true when enabled replaces the stored flag.
	viewed  bool
	enabled bool
}

func (v view) ratingAvg() *float64 {
	if v.rated {
		return v.rating.Average
	}
	return v.app.RatingAvg
}

func (v view) ratingCount() int64 {
	if v.rated {
		return int64(v.rating.Count)
	}
	return v.app.RatingCount
}

func (v view) isEnabled() bool {
	if v.viewed {
		return v.enabled
	}
	return v.app.Enabled
}

func (v view) item(index int) rules.Item {
	steps := 0
	if v.app.Integration != nil {
		steps = len(v.app.Integration.AuthSteps)
	}
	return rules.Item{
		Index: index, ID: v.app.ID, Name: v.app.Name, Description: v.app.Description, Category: v.app.Category,
		Capabilities: v.app.Capabilities, AuthSteps: steps, Popular: truthy(v.app.IsPopular),
		Installs: v.installs, RatingAvg: v.ratingAvg(), RatingCount: int(v.ratingCount()),
	}
}

func items(views []view) []rules.Item {
	out := make([]rules.Item, len(views))
	for i, v := range views {
		out[i] = v.item(i)
	}
	return out
}

// pick returns the views the items name, in the items' order.
func pick(views []view, chosen []rules.Item) []view {
	out := make([]view, len(chosen))
	for i, it := range chosen {
		out[i] = views[it.Index]
	}
	return out
}

func facts(app *App, deleting map[string]bool) rules.Facts {
	return rules.Facts{
		Owner: app.owner(), Approved: app.Approved, Private: app.Private, Disabled: truthy(app.Disabled),
		Popular: truthy(app.IsPopular), Persona: app.IsPersona(), MCP: app.HasMCP(),
		CreatorDeleting: deleting[app.owner()],
	}
}

// deleting asks which of the apps' creators are being deleted.
func (s *Service) deleting(ctx context.Context, call apix.Call, apps ...[]App) (map[string]bool, error) {
	seen := map[string]bool{}
	var owners []string
	for _, group := range apps {
		for i := range group {
			if owner := group[i].owner(); owner != "" && !seen[owner] {
				seen[owner] = true
				owners = append(owners, owner)
			}
		}
	}
	if len(owners) == 0 {
		return map[string]bool{}, nil
	}
	return s.ports.Creators.CurrentDeleting(ctx, call, owners)
}

// Cached records supply discovery order only. Recheck current parents before
// visibility, pagination and projection (database.apps.current_app_records).
func (s *Service) current(ctx context.Context, call apix.Call, hits []*App, extra []string) ([]App, error) {
	ids := make([]string, 0, len(hits)+len(extra))
	for _, app := range hits {
		ids = append(ids, app.ID)
	}
	ids = append(ids, extra...)
	if len(ids) == 0 {
		return nil, nil
	}
	current, err := s.ports.Catalog.ByIDs(ctx, call, ids)
	if err != nil {
		return nil, err
	}
	byID := make(map[string]*App, len(current))
	for i := range current {
		byID[current[i].ID] = &current[i]
	}
	out := make([]App, 0, len(current))
	for _, id := range ids {
		if app := byID[id]; app != nil {
			out = append(out, *app)
			delete(byID, id)
		}
	}
	return out, nil
}

// publicViews is the anonymous catalog: the approved public set after the visibility rule,
// ordered by weighted rating when reviews were asked for.
func (s *Service) publicViews(ctx context.Context, call apix.Call, withReviews bool) ([]view, error) {
	snapshot, err := s.ports.Catalog.Public(ctx, call, withReviews)
	if err != nil {
		return nil, err
	}
	snapshot.Apps, err = s.current(ctx, call, pointers(snapshot.Apps), nil)
	if err != nil {
		return nil, err
	}
	deleting, err := s.deleting(ctx, call, snapshot.Apps)
	if err != nil {
		return nil, err
	}
	viewer := call.AudienceUID()
	views := make([]view, 0, len(snapshot.Apps))
	for i := range snapshot.Apps {
		app := &snapshot.Apps[i]
		if rules.Decide(rules.SurfacePublic, facts(app, deleting), rules.Viewer{}) == rules.Listed {
			v := snapshotView(app, snapshot, withReviews)
			v.owner = viewer != "" && app.owner() == viewer
			views = append(views, v)
		}
	}
	if withReviews {
		views = pick(views, rules.ByWeightedRating(items(views)))
	}
	return views, nil
}

func snapshotView(app *App, snapshot Snapshot, rated bool) view {
	return view{app: app, installs: snapshot.Installs[app.ID], rated: rated, rating: snapshot.Ratings[app.ID]}
}

// enrich turns apps into views. An app the snapshot holds takes its counters from the
// snapshot; the rest are read in one batch. enabled is nil when the viewer's enabled set
// does not apply.
func (s *Service) enrich(ctx context.Context, call apix.Call, apps []*App, snapshot Snapshot, rated bool, enabled map[string]bool) ([]view, error) {
	var missing []string
	for _, app := range apps {
		if _, held := snapshot.Installs[app.ID]; !held {
			missing = append(missing, app.ID)
		}
	}
	installs, ratings, err := s.signals(ctx, call, missing, rated)
	if err != nil {
		return nil, err
	}
	views := make([]view, 0, len(apps))
	for _, app := range apps {
		v := snapshotView(app, snapshot, rated)
		v.owner = call.Tenant() != "" && call.Tenant() == app.owner()
		if count, read := installs[app.ID]; read {
			v.installs, v.rating = count, ratings[app.ID]
		}
		if enabled != nil {
			v.viewed, v.enabled = true, enabled[app.ID]
		}
		views = append(views, v)
	}
	return views, nil
}

// signals reads install counters, and review aggregates when rated, for ids.
func (s *Service) signals(ctx context.Context, call apix.Call, ids []string, rated bool) (map[string]int64, map[string]Rating, error) {
	if len(ids) == 0 {
		return nil, nil, nil
	}
	installs, err := s.ports.Signals.Installs(ctx, call, ids)
	if err != nil || !rated {
		return installs, nil, err
	}
	reviews, err := s.ports.Signals.Reviews(ctx, call, ids)
	if err != nil {
		return nil, nil, err
	}
	ratings := make(map[string]Rating, len(ids))
	for _, id := range ids {
		average, count := rules.Rating(reviews[id])
		ratings[id] = Rating{Average: average, Count: count}
	}
	return installs, ratings, nil
}

func set(values []string) map[string]bool {
	out := make(map[string]bool, len(values))
	for _, value := range values {
		out[value] = true
	}
	return out
}

// hidesLinks reports whether this client's responses carry no Stripe payment link. Cohort
// membership is not ported: the mount file refuses a configuration that would need it.
func (s *Service) hidesLinks(client clientBuild) bool {
	return rules.HidesPaymentLinks(rules.PlayFacts{
		Platform: client.platform, Build: client.build, MinBuild: s.ports.Config.PlayMinBuild,
		ModePlay: s.ports.Config.PlayMode, AccountKeySet: s.ports.Config.PlayAccountKeySet,
	})
}
