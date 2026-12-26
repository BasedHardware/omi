package supportadmin

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const ticketPath = "/v1/admin/device-diagnostics/{ticket}"

// TicketAuth requires FastAPI's X-Admin-Key on the ticket route before the
// standard admin verifier checks the key and records caller attribution.
type TicketAuth struct{ apix.Authenticator }

// Authenticate preserves the existing authentication of other admin routes.
func (a TicketAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if class == apix.AuthAdminKey && in.Path("ticket") != "" {
		if len(in.HeaderValues("X-Admin-Key")) == 0 {
			return apix.Principal{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"header", "X-Admin-Key"}, Msg: "Field required"})
		}
		if in.Header("X-Admin-Key") == "" {
			return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid admin key"}
		}
		in.URLPath = ticketPath
	}
	return a.Authenticator.Authenticate(ctx, class, in)
}

// DeviceTicket looks up one private bundle. The ticket index determines its owner.
func DeviceTicket(read func(context.Context, apix.Call, string) (map[string]any, error)) apix.Unit {
	p := apix.Policy{Auth: []apix.AuthClass{apix.AuthAdminKey}, Deletion: apix.GateNone, Effect: apix.EffectPureRead, AuthActivity: apix.AuthReadOnly, Surface: apix.SurfaceAdmin, DataDomain: apix.DomainMetrics, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone}
	route := apix.Route{Method: "GET", Pattern: ticketPath, Policy: p}
	if read != nil {
		route.Handle = apix.Typed(decodeTicket, func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			bundle, err := read(ctx, c, q.attributes.TicketID)
			if err != nil {
				return apix.Output{}, readError(err, "Ticket not found")
			}
			return output(map[string]any{"bundle": bundle})
		}, func(out apix.Output) apix.Output { return out })
	}
	return apix.Unit{Name: "device-diagnostics-read", Reasons: []apix.Reason{reasonNotFound, reasonUnavailable}, Routes: []apix.Route{route}}
}
