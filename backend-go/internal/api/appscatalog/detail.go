package appscatalog

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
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
	paid       bool
	link       *string
	thumbnails []string
}

// detail serves GET /v1/apps/{app_id}. The document is read uncached; the visibility rule
// decides whether to build the response.
func (s *Service) detail(ctx context.Context, call apix.Call, request detailRequest) (appDetail, error) {
	app, found, err := s.ports.Catalog.ByID(ctx, call, request.id)
	if err != nil {
		return appDetail{}, refused(err)
	}
	if !found && app.ID == "" {
		return appDetail{}, notFound()
	}
	if refusal := s.detailAccess(ctx, call, &app, found); refusal != nil {
		return appDetail{}, refusal
	}
	detail := appDetail{view: view{app: &app, author: call.Tenant() == app.owner(), rated: true, viewed: true}}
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
func (s *Service) detailAccess(ctx context.Context, call apix.Call, app *App, valid bool) error {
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
	if valid && rules.Decide(rules.SurfaceDetail, about, who) == rules.Listed {
		return nil
	}
	if rules.DetailAvailable(about, who) {
		if _, err = s.ports.Signals.Reviews(ctx, call, []string{app.ID}); err != nil {
			return refused(err)
		}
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
	if detail.reviews, detail.userReview, ok = listedReviews(entries, call.Tenant()); !ok {
		return notFound()
	}
	for i := range detail.reviews {
		projectReviewer(&detail.reviews[i], app.ID, app.owner(), call.Tenant())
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

func projectReviewer(review *rules.Review, id, owner, viewer string) {
	if review.UID == "" || viewer != "" && (viewer == owner || viewer == review.UID) {
		return
	}
	digest := sha256.Sum256([]byte(id + ":" + review.UID))
	review.UID = "anon_" + hex.EncodeToString(digest[:8])
}

// Reviews serves GET /v1/apps/{app_id}/reviews: the stored reviews that have text.
func (s *Service) Reviews(ctx context.Context, call apix.Call, id string) ([]rules.Review, error) {
	app, found, err := s.ports.Catalog.ByID(ctx, call, id)
	if err != nil {
		return nil, refused(err)
	}
	if !found && app.ID == "" {
		return []rules.Review{}, nil
	}
	viewer := call.AudienceUID()
	blocked, err := s.deleting(ctx, call, []App{app})
	if err != nil {
		return nil, refused(err)
	}
	if blocked[app.owner()] || ((viewer == "" || viewer != app.owner()) && (app.Private || !app.Approved)) {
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
			return nil, refusal(statusInternal, ReasonRecordMalformed, internalDetail)
		}
		projectReviewer(&review, id, app.owner(), viewer)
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
