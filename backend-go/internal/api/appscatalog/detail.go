package appscatalog

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type detailRequest struct {
	id     string
	client clientBuild
}

// appDetail is one app as the detail view serves it.
type appDetail struct {
	view         view
	reviews      []rules.Review
	userReview   *rules.Review
	accessReview string
	paid         bool
	link         *string
	thumbnails   []string
}

// detail serves GET /v1/apps/{app_id}. The document is read uncached; the visibility rule
// returns 404 for inaccessible apps.
func (s *Service) detail(ctx context.Context, call apix.Call, request detailRequest) (appDetail, error) {
	app, found, err := s.ports.Catalog.ByID(ctx, call, request.id)
	if err != nil {
		return appDetail{}, refused(err)
	}
	if !found {
		return appDetail{}, notFound()
	}
	if refusal := s.detailAccess(ctx, call, &app); refusal != nil {
		return appDetail{}, refusal
	}
	detail := appDetail{view: view{app: &app, owner: app.owner() == call.Tenant(), rated: true, viewed: true}}
	if err := s.detailSignals(ctx, call, &detail); err != nil {
		return appDetail{}, err
	}
	hidden := s.hidesLinks(request.client)
	detail.link = rules.PaymentLink(app.PaymentLink, hidden, call.Tenant())
	detail.thumbnails = app.ThumbnailURLs
	if len(app.Thumbnails) > 0 {
		detail.thumbnails = make([]string, 0, len(app.Thumbnails))
		for _, id := range app.Thumbnails {
			detail.thumbnails = append(detail.thumbnails,
				"https://storage.googleapis.com/"+s.ports.Config.ThumbnailBucket+"/"+id+".jpg")
		}
	}
	return detail, nil
}

func (s *Service) detailAccess(ctx context.Context, call apix.Call, app *App) error {
	deleting, err := s.deleting(ctx, call, []App{*app})
	if err != nil {
		return refused(err)
	}
	about, who := facts(app, deleting), rules.Viewer{UID: call.Tenant()}
	if rules.Decide(rules.SurfaceDetail, about, who) == rules.Listed {
		return nil
	}
	return notFound()
}

// detailSignals reads the counters, reviews and per-viewer facts of a visible app.
func (s *Service) detailSignals(ctx context.Context, call apix.Call, detail *appDetail) error {
	app := detail.view.app
	reviews, err := s.ports.Signals.Reviews(ctx, call, []string{app.ID})
	if err != nil {
		return refused(err)
	}
	entries := reviews[app.ID]
	average, count := rules.Rating(entries)
	detail.view.rating = Rating{Average: average, Count: count}
	var ok bool
	if detail.reviews, detail.userReview, ok = listedReviews(entries, app.ID, call.Tenant(), detail.view.owner); !ok {
		return notFound()
	}
	enabled, err := s.ports.Viewer.Enabled(ctx, call)
	if err != nil {
		return refused(err)
	}
	detail.view.enabled = set(enabled)[app.ID]
	if detail.view.enabled {
		grant, accessErr := s.ports.Viewer.Access(ctx, call, app.ID)
		if accessErr != nil {
			return refused(accessErr)
		}
		detail.accessReview = accessReview(app, grant)
	}
	installs, err := s.ports.Signals.Installs(ctx, call, []string{app.ID})
	if err != nil {
		return refused(err)
	}
	detail.view.installs = installs[app.ID]
	if detail.paid = s.ports.Config.reviewer(strings.TrimSpace(call.Tenant())); !detail.paid {
		detail.paid, err = s.ports.Viewer.Paid(ctx, call, app.ID)
	}
	return refused(err)
}

// A missing grant requires review even for an app requesting no access.
func accessReview(app *App, grant []string) string {
	requested := []string{}
	for _, c := range app.Capabilities {
		requested = append(requested, "capability:"+c)
	}
	if n := app.Notification; n != nil {
		for _, scope := range n.Scopes {
			requested = append(requested, "scope:"+scope)
		}
	}
	if i := app.Integration; i != nil {
		for _, action := range i.Actions {
			requested = append(requested, "action:"+action)
		}
		if trigger := text(i.TriggersOn); trigger != "" {
			requested = append(requested, "trigger:"+trigger)
		}
	}
	slices.Sort(requested)
	requested = slices.Compact(requested)
	for _, key := range requested {
		if !slices.Contains(grant, key) {
			grant = nil
			break
		}
	}
	if grant != nil {
		return ""
	}
	for i, key := range requested {
		if raw, err := json.Marshal(key); err == nil {
			requested[i] = string(raw)
		}
	}
	return "[" + strings.Join(requested, ", ") + "]"
}

func reviewForViewer(r rules.Review, appID, viewer string, owner bool) rules.Review {
	if !owner && r.UID != "" && r.UID != viewer {
		digest := sha256.Sum256([]byte(appID + ":" + r.UID))
		r.UID = "anon_" + hex.EncodeToString(digest[:8])
	}
	return r
}

// listedReviews returns the reviews with text and the viewer's own review. ok is false
// when one of them is not a review the wire model accepts.
func listedReviews(entries []rules.ReviewEntry, appID, viewer string, owner bool) (listed []rules.Review, own *rules.Review, ok bool) {
	listed = []rules.Review{}
	for _, entry := range entries {
		mine := entry.Reviewer == viewer
		if !mine && !rules.HasText(entry) {
			continue
		}
		review, valid := rules.BuildReview(entry.Fields)
		if !valid {
			return nil, nil, false
		}
		if rules.HasText(entry) {
			listed = append(listed, reviewForViewer(review, appID, viewer, owner))
		}
		if mine {
			own = &review
		}
	}
	return listed, own, true
}

// Reviews serves GET /v1/apps/{app_id}/reviews: the stored reviews that have text.
func (s *Service) Reviews(ctx context.Context, call apix.Call, id string) ([]rules.Review, error) {
	app, found, err := s.ports.Catalog.ByID(ctx, call, id)
	if err != nil {
		return nil, refused(err)
	}
	viewer := call.AudienceUID()
	owner := viewer != "" && viewer == app.owner()
	if !found || (!owner && (app.Private || !app.Approved)) {
		return []rules.Review{}, nil
	}
	var deleting map[string]bool
	if app.owner() != "" {
		deleting, err = s.ports.Creators.CurrentDeleting(ctx, call, []string{app.owner()})
	}
	if err != nil {
		return nil, refused(err)
	}
	if deleting[app.owner()] {
		return []rules.Review{}, nil
	}
	reviews, err := s.ports.Signals.Reviews(ctx, call, []string{id})
	if err != nil {
		return nil, refused(err)
	}
	listed := []rules.Review{}
	for _, entry := range reviews[id] {
		if !rules.HasText(entry) {
			continue
		}
		review, ok := rules.BuildReview(entry.Fields)
		if !ok {
			return nil, refusal(statusInternal, ReasonReviewMalformed, internalDetail)
		}
		listed = append(listed, reviewForViewer(review, id, viewer, owner))
	}
	return listed, nil
}

// TesterCheck serves GET /v1/apps/tester/check.
func (s *Service) TesterCheck(ctx context.Context, call apix.Call, _ struct{}) (bool, error) {
	grant, err := s.ports.Viewer.Tester(ctx, call)
	return grant.Is, refused(err)
}

// Plans serves GET /v1/app/plans: the payment plans offered to the viewer. A marketplace
// reviewer is offered none.
func (s *Service) Plans(_ context.Context, call apix.Call, _ struct{}) ([]rules.Option, error) {
	if call.Tenant() == "" || s.ports.Config.reviewer(strings.TrimSpace(call.Tenant())) {
		return []rules.Option{}, nil
	}
	return paymentPlans(), nil
}
