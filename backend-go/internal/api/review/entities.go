package review

import (
	"context"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// EntityList carries truncation separately from the response model.
type EntityList struct {
	Entities  []Entity `json:"entities"`
	Truncated bool     `json:"-"`
}

// ConversationReader resolves associations visible to the calling client.
type ConversationReader interface {
	ConversationEntities(context.Context, apix.Call, string, string, string) (EntityList, error)
}

// ConversationEntities stays independent of the deployed review allowlist.
func ConversationEntities(reader ConversationReader, enabled bool) apix.Unit {
	const pattern = "/v1/conversations/{conversation_id}/entities"
	route := disabledRoute(pattern, disabledError)
	if enabled {
		route.Policy = feedPolicy("review:read", 120, time.Hour)
		route.Policy.Headers = []string{"X-App-Platform", "X-App-Version"}
		route.Handle = func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			id := in.Path("conversation_id")
			if utf8.RuneCountInString(id) > 128 {
				return apix.Output{}, &apix.Error{Status: 404, Reason: EntityRead, Detail: "Invalid entity id"}
			}
			rows, err := reader.ConversationEntities(ctx, c, id, in.Header("X-App-Platform"), in.Header("X-App-Version"))
			out := apix.Output{Body: rows}
			if rows.Truncated {
				out.Header = map[string]string{"X-Omi-List-Truncated": "true"}
			}
			return out, err
		}
	}
	return apix.Unit{Name: "conversation-entities", Reasons: []apix.Reason{disabled, EntityRead, malformedProjection}, Routes: []apix.Route{route}}
}
