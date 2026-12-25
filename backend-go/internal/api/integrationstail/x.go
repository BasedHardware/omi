package integrationstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// State owns owner-fenced X connections.
type State interface {
	Disconnect(context.Context, apix.Call, time.Time) error
}

// X imports public posts. A nil handle re-reads the account already saved.
type X interface {
	Sync(context.Context, apix.Call, *string) (Sync, error)
}

// Sync reports provider results without executing extraction in the request.
type Sync struct {
	Success  bool    `json:"success"`
	Source   *string `json:"source"`
	Posts    int     `json:"new_posts"`
	Memories int     `json:"memories_created"`
	Error    *string `json:"error"`
}

func handle(in apix.Input) (*string, *apix.Error) {
	values := in.Query("handle")
	if len(values) == 0 {
		return nil, nil
	}
	return &values[len(values)-1], nil
}

func (p Ports) disconnect(ctx context.Context, c apix.Call) (result, error) {
	return result{"success": true}, p.State.Disconnect(ctx, c, p.Clock.Now().UTC())
}
func (p Ports) xRoutes() []apix.Route {
	return []apix.Route{
		// Released desktop apps still ask to sign in. This code is the one they put into words.
		route("GET", "/v1/x/oauth-url", apix.BodyNone, apix.NoInputJSON(func(context.Context, apix.Call) (result, error) {
			return result{"success": false, "auth_url": nil, "error": "x_oauth_not_configured"}, nil
		})),
		route("POST", "/v1/x/sync", apix.BodyNone, apix.Typed(handle, func(ctx context.Context, c apix.Call, name *string) (Sync, error) { return p.X.Sync(ctx, c, name) }, body[Sync])),
		route("POST", "/v1/x/disconnect", apix.BodyNone, apix.NoInputJSON(p.disconnect)),
	}
}
