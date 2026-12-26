package appscatalog

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// NotificationStore validates current installation and reserves one hourly slot.
type NotificationStore interface {
	InstalledApp(context.Context, apix.Call, string) (App, error)
	ReserveNotification(context.Context, apix.Call, string) (map[string]string, error)
}

// Delivery sends a notification to the given recipient after policy checks.
type Delivery interface {
	Deliver(context.Context, apix.Call, string, string, string, map[string]string)
}

// NotificationUnit keeps the reservation on delivery failure, as the Python dispatcher does.
func NotificationUnit(store NotificationStore, sender Delivery, c clock.Clock, id func() string) apix.Unit {
	p := policy(true, apix.EffectMutation)
	p.Auth = []apix.AuthClass{apix.AuthDevAPIKey}
	p.Surface = apix.SurfaceDeveloperAPI
	handler := func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		app, err := store.InstalledApp(ctx, call, in.Path("app_id"))
		if err != nil {
			return apix.Output{}, refused(err)
		}
		q := query{in: in}
		message, _ := q.last("message")
		data := map[string]string{"id": id(), "created_at": isoUTC(c.Now()), "sender": "ai", "plugin_id": app.ID, "from_integration": "true", "type": "text", "notification_type": "plugin", "text": message, "navigate_to": "/chat/" + app.ID}
		headers, err := store.ReserveNotification(ctx, call, app.ID)
		if err != nil {
			return apix.Output{}, refused(err)
		}
		out := apix.Output{Header: headers, Body: map[string]string{"status": "Ok"}}
		sender.Deliver(ctx, call, call.Tenant(), app.Name+" says", message, data)
		return out, nil
	}
	return apix.Unit{Name: "app-notification", Reasons: Reasons(), Routes: []apix.Route{{Method: "POST", Pattern: "/v2/integrations/{app_id}/notification", Policy: p, Handle: handler}}}
}

func isoUTC(now time.Time) string {
	if now.Nanosecond()/1000 == 0 {
		return now.UTC().Format("2006-01-02T15:04:05-07:00")
	}
	return now.UTC().Format("2006-01-02T15:04:05.000000-07:00")
}
