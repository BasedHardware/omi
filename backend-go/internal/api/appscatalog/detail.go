package appscatalog

import (
	"context"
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
	view       view
	reviews    []rules.Review
	userReview *rules.Review
	usage      *Usage
	paid       bool
	link       *string
	thumbnails []string
}

// detail serves GET /v1/apps/{app_id}. The document is read uncached; the visibility rule
// decides between the app, not found and forbidden.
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
	detail := appDetail{view: view{app: &app, rated: true, viewed: true}}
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

// detailAccess applies the visibility rule, reading the tester document only when the
// decision depends on it.
func (s *Service) detailAccess(ctx context.Context, call apix.Call, app *App) error {
	deleting, err := s.deleting(ctx, call, []App{*app})
	if err != nil {
		return refused(err)
	}
	about, who := facts(app, deleting), rules.Viewer{UID: call.Tenant()}
	if rules.DetailNeedsTester(about, who) {
		grant, testerErr := s.ports.Viewer.Tester(ctx, call)
		if testerErr != nil {
			return refused(testerErr)
		}
		who.Tester = grant.Is
	}
	switch rules.Decide(rules.SurfaceDetail, about, who) {
	case rules.Listed:
		return nil
	case rules.Forbidden:
		return refusal(statusForbidden, ReasonAppForbidden, "You are not authorized to view this app")
	case rules.NotFound, rules.Hidden:
	}
	return notFound()
}

// detailSignals reads the counters, reviews and per-viewer facts of a visible app.
func (s *Service) detailSignals(ctx context.Context, call apix.Call, detail *appDetail) error {
	app := detail.view.app
	if !app.Private {
		usage, err := s.ports.Signals.Usage(ctx, call, app.ID)
		if err != nil {
			return refused(err)
		}
		detail.usage = &usage
	}
	reviews, err := s.ports.Signals.Reviews(ctx, call, []string{app.ID})
	if err != nil {
		return refused(err)
	}
	entries := reviews[app.ID]
	average, count := rules.Rating(entries)
	detail.view.rating = Rating{Average: average, Count: count}
	var ok bool
	if detail.reviews, detail.userReview, ok = listedReviews(entries, call.Tenant()); !ok {
		return notFound()
	}
	enabled, err := s.ports.Viewer.Enabled(ctx, call)
	if err != nil {
		return refused(err)
	}
	detail.view.enabled = set(enabled)[app.ID]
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

// listedReviews returns the reviews with text and the viewer's own review. ok is false
// when one of them is not a review the wire model accepts.
func listedReviews(entries []rules.ReviewEntry, viewer string) (listed []rules.Review, own *rules.Review, ok bool) {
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
			listed = append(listed, review)
		}
		if mine {
			own = &review
		}
	}
	return listed, own, true
}

// Reviews serves GET /v1/apps/{app_id}/reviews: the stored reviews that have text.
func (s *Service) Reviews(ctx context.Context, call apix.Call, id string) ([]rules.Review, error) {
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
		listed = append(listed, review)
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
