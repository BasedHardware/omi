package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Submissions reads unapproved public records for the admin review queue.
type Submissions interface {
	PendingApps(context.Context, apix.Call, bool) ([]map[string]any, error)
}

// PendingUnit keeps additional fields as the admin response model does.
func PendingUnit(store Submissions) apix.Unit {
	p := policy(false, apix.EffectPureRead)
	p.Auth = []apix.AuthClass{apix.AuthAdminKey}
	p.Surface = apix.SurfaceAdmin
	h := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		q := query{in: in}
		versions := q.flagOr("review_versions", false)
		if err := q.refusal(); err != nil {
			return apix.Output{}, err
		}
		rows, err := store.PendingApps(ctx, c, versions)
		if err != nil {
			return apix.Output{}, err
		}
		out := apix.Output{Body: rows}
		if versions {
			out.Header = map[string]string{"X-Omi-App-Review-Versioning": "1"}
		}
		for i, row := range rows {
			clean, credentials := redactApp(row)
			if versions {
				clean["review_has_credentials"] = credentials
			}
			if !validSubmission(clean) {
				return apix.Output{}, internalRefusal(ReasonRecordMalformed)
			}
			rows[i] = clean
		}
		return out, nil
	}
	return apix.Unit{Name: "app-pending", Reasons: Reasons(), Routes: []apix.Route{{Method: "GET", Pattern: "/v1/apps/public/unapproved", Policy: p, Handle: h}}}
}

func validSubmission(row map[string]any) bool {
	for _, key := range []string{"id", "name", "uid", "status", "category", "author", "description", "image"} {
		v := row[key]
		if _, ok := v.(string); v != nil && !ok {
			return false
		}
		row[key] = v
	}
	v, ok := row["capabilities"]
	if !ok {
		row["capabilities"] = []string{}
		return true
	}
	caps, ok := v.([]any)
	if !ok {
		return false
	}
	for _, capability := range caps {
		if _, ok := capability.(string); !ok {
			return false
		}
	}
	return true
}
