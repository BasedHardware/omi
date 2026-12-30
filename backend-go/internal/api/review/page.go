package review

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// EntityRead labels unsuccessful entity page projections.
const EntityRead apix.Reason = "review_entity_read"

// PageReader can publish a pending identity question while assembling a page.
type PageReader interface {
	EntityPage(context.Context, apix.Call, string, string, string) (map[string]any, bool, error)
}

// Pages keeps the offer write outside the read-only Review unit.
func Pages(reader PageReader, enabled bool) apix.Unit {
	const pattern = "/v1/entities/{entity_id}/page"
	route := disabledRoute(pattern, disabledError)
	if enabled {
		route.Policy = feedPolicy("review:read", 120, time.Hour)
		route.Policy.Headers = []string{"X-App-Platform", "X-App-Version"}
		route.Handle = func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			page, truncated, err := reader.EntityPage(ctx, c, in.Path("entity_id"), in.Header("X-App-Platform"), in.Header("X-App-Version"))
			out := apix.Output{Body: page}
			if truncated {
				out.Header = map[string]string{"X-Omi-List-Truncated": "true"}
			}
			return out, err
		}
	}
	route.Policy.Effect = apix.EffectMutation
	return apix.Unit{Name: "entity-pages", Reasons: []apix.Reason{disabled, EntityRead, malformedProjection}, Routes: []apix.Route{route}}
}
