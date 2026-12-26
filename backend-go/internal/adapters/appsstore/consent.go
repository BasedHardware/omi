package appsstore

import (
	"context"
	"errors"
	"net/http"
	"net/url"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Consent handles the Firebase identity supplied inside the consent form.
type Consent struct {
	store     *Store
	verify    func(context.Context, string) (string, error)
	transport http.RoundTripper
	slots     chan struct{}
}

// NewConsent shares the install and setup adapters with the marketplace.
func NewConsent(s *Store, verify func(context.Context, string) (string, error), tr http.RoundTripper) *Consent {
	return &Consent{s, verify, tr, make(chan struct{}, 64)}
}

// VerifyFirebase applies the normal deletion decision before reading the requested app.
func (a *Consent) VerifyFirebase(ctx context.Context, c apix.Call, token string) (string, error) {
	if err := c.Err(); err != nil {
		return "", err
	}
	uid, err := a.verify(ctx, token)
	if err != nil || uid == "" {
		return "", err
	}
	marker, err := a.store.docs.ReadDeletionMarker(ctx, uid)
	if err != nil {
		return "", &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: map[string]any{"code": "account_deletion_state_unavailable", "retryable": true}}
	}
	if gate := rules.Gate(marker != nil, marker[markerStatusField]); gate.Blocked {
		return "", &apix.Error{Status: 403, Reason: apix.ReasonAccountDeleting, Detail: map[string]any{"code": gate.Code, "status": gate.Status, "retryable": false}}
	}
	return uid, nil
}

// App checks the stored registration directly, including already-enabled private apps.
func (a *Consent) App(ctx context.Context, c apix.Call, uid, id string) (mcpoauth.App, bool, error) {
	var out mcpoauth.App
	app, found, err := a.store.ByID(ctx, c, id)
	if err != nil || !found {
		return out, false, err
	}
	if app.Owner != nil {
		out.Owner = *app.Owner
		if out.Owner != "" {
			blocked, readErr := a.store.Deleting(ctx, c, []string{out.Owner})
			if readErr != nil || blocked[out.Owner] {
				return out, false, readErr
			}
		}
	}
	ext := app.Integration
	if ext == nil || ext.AppHomeURL == nil || *ext.AppHomeURL == "" {
		return out, true, nil
	}
	out.External, out.Home, out.Private = true, *ext.AppHomeURL, app.Private
	if slices.Contains(app.Capabilities, "external_integration") && ext.SetupCompletedURL != nil {
		out.SetupURL = *ext.SetupCompletedURL
	}
	enabled, err := a.store.redis.SMembers(ctx, "users:"+uid+":enabled_plugins")
	if err != nil {
		return out, false, err
	}
	out.Enabled = slices.Contains(enabled, id)
	if out.Enabled {
		return out, true, nil
	}
	return a.authorize(ctx, marketOwner{c, uid}, app, out)
}

func (a *Consent) authorize(ctx context.Context, owner marketOwner, app appscatalog.App, out mcpoauth.App) (mcpoauth.App, bool, error) {
	uid := owner.uid

	if out.Private && out.Owner != uid {
		grant, readErr := a.store.tester(ctx, owner)
		if readErr != nil {
			return out, false, readErr
		}
		out.PrivateDenied = !grant.Is
	}
	if app.IsPaid != nil && *app.IsPaid {
		out.PaidAppID = app.ID
	}
	return out, true, nil
}

// HasPaid reads the entitlement after setup verification.
func (a *Consent) HasPaid(ctx context.Context, c apix.Call, uid, id string) (bool, error) {
	return a.store.paid(ctx, marketOwner{c, uid}, id)
}

// Enable mutates only the owner established by VerifyFirebase.
func (a *Consent) Enable(ctx context.Context, c apix.Call, uid, id string, app mcpoauth.App) error {
	owner := marketOwner{c, uid}
	added, err := a.store.membership(ctx, owner, id, true)
	if err != nil || !added || app.Private || app.Owner == uid {
		return err
	}
	grant, err := a.store.tester(ctx, owner)
	if err != nil || grant.Is {
		return err
	}
	return a.store.countInstall(ctx, owner, id, true)
}

// PublicTarget validates the scheme. PublicTransport checks the resolved IP at dial time.
func (a *Consent) PublicTarget(_ context.Context, c apix.Call, target string) bool {
	u, err := url.Parse(target)
	return err == nil && c.Err() == nil && u.User == nil && u.Hostname() != "" && (u.Scheme == "https" || u.Scheme == "http")
}

// SetupComplete distinguishes a non-object reply from invalid JSON.
func (a *Consent) SetupComplete(ctx context.Context, c apix.Call, target, uid string) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	value, err := checkSetup(ctx, a.transport, a.slots, uid, target, true)
	switch {
	case errors.Is(err, appscatalog.ErrSetupURL):
		return false, mcpoauth.ReadError(400, "This app is misconfigured (setup URL is not a public address). Please contact the app developer.")
	case errors.Is(err, errSetupBody):
		return false, mcpoauth.ReadError(503, "Could not verify app setup due to an invalid response from the app. Please contact app developer or support.")
	case err != nil:
		return false, err
	}
	switch v := value["is_setup_completed"].(type) {
	case nil:
		return false, nil
	case bool:
		return v, nil
	case float64:
		return v != 0, nil
	case string:
		return v != "", nil
	case []any:
		return len(v) > 0, nil
	case map[string]any:
		return len(v) > 0, nil
	default:
		return false, nil
	}
}
