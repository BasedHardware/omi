package apix

import (
	"context"
	"errors"
)

// AuthActivityMode governs admission writes independently of the handler.
type AuthActivityMode uint8

const (
	// AuthReadOnly preserves authentication and all fences without activity writes.
	AuthReadOnly AuthActivityMode = iota
	// AuthWithActivityHooks runs the server's hook before dispatch on full mounts.
	AuthWithActivityHooks
)

// Activity carries only the authenticated tenant, route and untrusted device hints.
// Pattern is the mounted template, never the raw URL.
type Activity struct {
	Tenant, Method, Pattern               string
	AppPlatform, DeviceIDHash, AppVersion string
}

// ActivityHook runs synchronously after admission. Implementations must be
// concurrency safe, respect ctx and fence writes. Best-effort registration
// and recovery cannot return a refusal or change the authenticated principal.
type ActivityHook func(ctx context.Context, activity Activity)

func (p Policy) validateActivity(hook ActivityHook) error {
	switch p.AuthActivity {
	case AuthReadOnly:
		return nil
	case AuthWithActivityHooks:
		if hook == nil {
			return errors.New("AuthWithActivityHooks requires Config.ActivityHook")
		}
		if p.Deletion != GateEnforced {
			return errors.New("AuthWithActivityHooks requires GateEnforced")
		}
		for _, class := range p.Auth {
			if class != AuthFirebaseUser && class != AuthAdminKeyUID {
				return errors.New("AuthWithActivityHooks requires Firebase user or admin UID authentication")
			}
		}
		return nil
	}
	return errors.New("invalid Policy.AuthActivity")
}
