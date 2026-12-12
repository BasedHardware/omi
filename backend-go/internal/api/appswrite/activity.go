package appswrite

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (a action) install(enable bool) (data, error) {
	count := a.app != nil && a.app["private"] != true && a.app["uid"] != a.uid && !a.tester
	changed, err := a.Install(a.id, enable, count)
	if err != nil {
		return nil, err
	}
	if !enable && !changed {
		return nil, refuse(404, "App not found")
	}
	return ok(), nil
}

func (a action) enable(ctx context.Context, c apix.Call) (data, error) {
	if a.app["disabled"] == true {
		return nil, refuse(400, a.disabled())
	}
	if a.app["is_paid"] == true && !a.Billing.Reviewer(a.uid) {
		paid, err := a.Paid(a.id)
		if err != nil {
			return nil, err
		}
		if !paid {
			return nil, refuse(403, "This app requires a paid subscription. Complete the purchase on the app page, then try again.")
		}
	}
	if has(a.app["capabilities"], "external_integration") {
		ext := obj(a.app["external_integration"])
		if ext == nil {
			return nil, refuse(422, "This app is missing its integration setup configuration. Contact its developer.")
		}
		if str(ext, "setup_completed_url") != "" {
			done, err := a.Integrations.Setup(ctx, c, a.id, ext)
			if err != nil {
				return nil, err
			}
			if !done {
				return nil, refuse(400, incomplete(ext))
			}
		}
	}
	return a.install(true)
}

func incomplete(ext data) string {
	if len(list(ext["auth_steps"])) > 0 || str(ext, "setup_instructions_file_path") != "" {
		return "App setup is not completed. Open the app setup instructions and connect the required account, then try again."
	}
	return "App setup is not completed. Finish the setup on the developer side, then try again."
}

func (a action) disabled() string {
	when := ""
	if at := str(a.app, "disabled_at"); at != "" {
		when = " on " + at[:min(len(at), 10)]
	}
	if a.app["uid"] == a.uid {
		cause := ""
		if detail := str(a.app, "disabled_error"); detail != "" {
			cause = " Last error: " + detail + "."
		}
		return "This app was automatically disabled" + when + " after its webhook endpoint failed for 72 hours." + cause + " Fix the endpoint, then press Re-enable on the app page."
	}
	return "This app was disabled" + when + " because its endpoint stopped responding. Its developer has to re-enable it."
}

// Rating derives the catalog mean and count, including score-only reviews.
func Rating(reviews map[string]data) (*float64, int) {
	if len(reviews) == 0 {
		return nil, 0
	}
	var sum float64
	for _, r := range reviews {
		if value, ok := score(r["score"]); ok {
			sum += value
		}
	}
	mean := sum / float64(len(reviews))
	return &mean, len(reviews)
}

func (a action) review(ctx context.Context, c apix.Call) (data, error) {
	uid, target, text := a.uid, str(a.app, "uid"), str(a.body, "review")
	switch {
	case a.op == "reply":
		if target != a.uid {
			return nil, refuse(403, "You are not authorized to reply to this app review")
		}
		uid = str(a.body, "reviewer_uid")
		target, text = uid, str(a.body, "response")
	case target == a.uid:
		return nil, refuse(403, "You are not authorized to review your own app")
	case a.app["private"] == true:
		return nil, refuse(403, "You are not authorized to review this app")
	}
	all, err := a.Reviews(a.id)
	if err != nil {
		return nil, err
	}
	old := all[uid]
	if len(old) == 0 && a.op != "review" {
		return nil, refuse(404, "Review not found")
	}
	next := a.revision(uid, old)
	if err = a.SaveReview(a.id, uid, a.app, next); err != nil {
		return nil, err
	}
	if text != "" {
		a.Integrations.Notify(ctx, c, target, a.id, str(a.app, "name"), text)
	}
	return ok(), nil
}

func (a action) revision(uid string, old data) data {
	now := a.now.Format("2006-01-02T15:04:05.000000-07:00")
	if a.op == "reply" {
		old["response"], old["responded_at"] = a.body["response"], now
		if v, exists := old["score"]; exists {
			old["score"], _ = score(v)
		}
		return old
	}
	next := data{"score": a.body["score"], "review": str(a.body, "review"), "username": str(a.body, "username"), "response": str(old, "response"), "rated_at": now, "uid": uid}
	if old["responded_at"] != nil {
		next["responded_at"] = old["responded_at"]
	}
	if a.op == "edit" {
		next["updated_at"], next["rated_at"] = now, old["rated_at"]
		if a.body["username"] == nil {
			next["username"] = str(old, "username")
		}
	}
	return next
}
