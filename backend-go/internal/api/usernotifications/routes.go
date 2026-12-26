package usernotifications

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	reasonRange         apix.Reason = "notification_setting_range"
	reasonSuperseded    apix.Reason = "token_registration_superseded"
	reasonTimeZoneWrite apix.Reason = "notification_timezone_write_failed"
)

type answer map[string]any

func output[T any](body T) apix.Output           { return apix.Output{Body: body} }
func nothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func read[T any](fn func(context.Context, apix.Call) (T, error)) apix.HandlerFunc {
	return apix.Typed(nothing, func(ctx context.Context, call apix.Call, _ struct{}) (T, error) {
		return fn(ctx, call)
	}, output[T])
}

// Unit binds notification settings and device registration to apix.
func Unit(settings SettingsStore, registrationStore RegistrationStore, activity ClientActivityStore) apix.Unit {
	get := apix.Policy{
		// Even settings GETs can record client activity.
		Effect: apix.EffectMutation,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
		Headers: []string{"X-App-Platform", "X-Device-Id-Hash", "X-App-Version"},
	}
	body := get
	body.MaxBodyBytes = 64 << 10
	body.JSONBody = true
	const prefix = "/v1/users/"
	unit := apix.Unit{Name: "user-notifications", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: prefix + "fcm-token", Policy: body, Handle: apix.Typed(decodeRegistration, func(ctx context.Context, call apix.Call, registration Registration) (answer, error) {
			accepted, err := registrationStore.Register(ctx, call, registration)
			if err == nil && !accepted {
				err = &apix.Error{Status: 409, Reason: reasonSuperseded, Detail: "Push token registration was superseded"}
			}
			return answer{"status": "Ok"}, err
		}, output[answer])},
		{Method: "PUT", Pattern: prefix + "time-zone", Policy: body, Handle: apix.Typed(decodeTimeZone, func(ctx context.Context, call apix.Call, zone string) (answer, error) {
			return answer{"status": "Ok"}, registrationStore.SyncTimeZone(ctx, call, zone)
		}, output[answer])},
		{Method: "GET", Pattern: prefix + "notification-settings", Policy: get, Handle: read(settings.ReadPreferences)},
		{Method: "PATCH", Pattern: prefix + "notification-settings", Policy: body, Handle: apix.Typed(decodePreferences, settings.UpdatePreferences, output[Preferences])},
		{Method: "GET", Pattern: prefix + "mentor-notification-settings", Policy: get, Handle: read(func(ctx context.Context, call apix.Call) (answer, error) {
			value, err := settings.ReadMentorFrequency(ctx, call)
			return answer{"frequency": value}, err
		})},
		{Method: "PATCH", Pattern: prefix + "mentor-notification-settings", Policy: body, Handle: apix.Typed(decodeMentor, func(ctx context.Context, call apix.Call, frequency int) (answer, error) {
			if frequency < 0 || frequency > 5 {
				return nil, &apix.Error{Status: 400, Reason: reasonRange, Detail: "Invalid frequency. Must be between 0 and 5."}
			}
			return answer{"status": "ok", "message": nil}, settings.UpdateMentorFrequency(ctx, call, frequency)
		}, output[answer])},
		{Method: "GET", Pattern: prefix + "daily-summary-settings", Policy: get, Handle: read(settings.ReadSchedule)},
		{Method: "PATCH", Pattern: prefix + "daily-summary-settings", Policy: body, Handle: apix.Typed(decodeSchedule, func(ctx context.Context, call apix.Call, patch SchedulePatch) (answer, error) {
			if patch.Hour != nil && (*patch.Hour < 0 || *patch.Hour > 23) {
				return nil, &apix.Error{Status: 400, Reason: reasonRange, Detail: "Hour must be between 0 and 23"}
			}
			return answer{"status": "ok", "message": nil, "depth": patch.Depth}, settings.UpdateSchedule(ctx, call, patch)
		}, output[answer])},
	}}
	if activity != nil {
		for i := range unit.Routes {
			unit.Routes[i].Handle = withClientActivity(activity, unit.Routes[i].Handle)
		}
	}
	return unit
}

// TimeZoneWriteError reports a retryable timezone persistence failure.
func TimeZoneWriteError() error {
	return &apix.Error{Status: 503, Reason: reasonTimeZoneWrite, Detail: "Time zone could not be saved; retry later"}
}
