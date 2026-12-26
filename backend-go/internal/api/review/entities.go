package review

import (
	"context"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	entitiesPath = "/v1/conversations/{conversation_id}/entities"
	// EntityRead labels unsuccessful conversation projections.
	EntityRead apix.Reason = "review_entity_read"
)

// EntityList carries the bounded projection and its response header separately.
type EntityList struct {
	Entities  []Entity `json:"entities"`
	Truncated bool     `json:"-"`
}

func entityRoute(reader Reader) apix.Route {
	return apix.Route{Method: "GET", Pattern: entitiesPath, Policy: feedPolicy("review:read", 120, time.Hour),
		Handle: apix.Typed(func(in apix.Input) (string, *apix.Error) {
			id := in.Path("conversation_id")
			if utf8.RuneCountInString(id) > 128 {
				return "", &apix.Error{Status: 404, Reason: EntityRead, Detail: "Invalid entity id"}
			}
			return id, nil
		}, func(ctx context.Context, call apix.Call, id string) (EntityList, error) {
			return reader.ConversationEntities(ctx, call, id)
		}, func(rows EntityList) apix.Output {
			out := apix.Output{Body: rows}
			if rows.Truncated {
				out.Header = map[string]string{"X-Omi-List-Truncated": "true"}
			}
			return out
		})}
}
