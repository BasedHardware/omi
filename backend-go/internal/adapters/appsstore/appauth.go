package appsstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// AppAuth authenticates the credential of the app named in the path.
type AppAuth struct {
	Store     *Store
	Developer apix.Authenticator
}

// Authenticate selects app-key verification only for the exact integration route.
func (a AppAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	app := in.Path("app_id")
	base := "/v2/integrations/" + app + "/"
	disabled := notInstalled()
	switch {
	case app != "" && in.Method == http.MethodGet && in.URLPath == base+"tasks":
		if _, invalid := appscatalog.TaskParams(in); invalid != nil {
			return apix.Principal{}, invalid
		}
		disabled = notEnabled()
	case app != "" && in.Method == http.MethodPost && in.URLPath == base+"notification":
		if invalid := missingNotificationFields(in); invalid != nil {
			return apix.Principal{}, invalid
		}
	default:
		if a.Developer != nil {
			return a.Developer.Authenticate(ctx, class, in)
		}
		return apix.Principal{}, invalidAppKey()
	}
	header := in.Header("Authorization")
	if !strings.HasPrefix(header, "Bearer ") {
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Missing or invalid Authorization header. Must be 'Bearer API_KEY'"}
	}
	values := in.Query("uid")
	uid := values[len(values)-1]
	key := strings.TrimPrefix(strings.ReplaceAll(header, "Bearer ", ""), "sk_")
	if denied := a.Store.checkAppKey(ctx, app, key); denied != nil {
		return apix.Principal{}, denied
	}
	if uid == "" {
		return apix.Principal{}, disabled
	}
	marker, err := a.Store.docs.ReadDeletionMarker(ctx, uid)
	if err != nil {
		return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Temporarily unavailable. Try again shortly.", Header: map[string]string{"Retry-After": "1"}}
	}
	if docstore.Blocks(marker != nil, marker[markerStatusField]) {
		return apix.Principal{}, disabled
	}
	return apix.Principal{Class: apix.AuthDevAPIKey, Tenant: uid, RateKey: app + ":" + uid}, nil
}

func invalidAppKey() *apix.Error {
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid API key"}
}

func notInstalled() *apix.Error {
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "User does not have this app installed"}
}

func (s *Store) checkAppKey(ctx context.Context, app, key string) *apix.Error {
	parent, err := docstore.Doc(appsCollection, app)
	if err != nil {
		return invalidAppKey()
	}
	digest := sha256.Sum256([]byte(key))
	matches, err := s.docs.ScanGlobalChildren(ctx, parent, docstore.GroupScan{Collection: "api_keys", Fields: []string{"hashed"}, Filters: []docstore.Filter{{Field: "hashed", Operator: "==", Value: hex.EncodeToString(digest[:])}}, Limit: 1})
	unavailable := &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Temporarily unable to verify app status"}
	if err != nil {
		return unavailable
	}
	if len(matches) == 0 {
		return invalidAppKey()
	}
	var row map[string]any
	if raw, hit, readErr := s.redis.Get(ctx, "apps:projection:v2:"+app); readErr == nil && hit {
		if json.Unmarshal([]byte(raw), &row) != nil {
			row = nil
		}
	}
	if len(row) == 0 {
		found, readErr := s.docs.ReadGlobal(ctx, parent, &row)
		if readErr != nil {
			return unavailable
		}
		if !found || len(row) == 0 {
			return invalidAppKey()
		}
	}
	if owner, ok := row["uid"].(string); ok && strings.TrimSpace(owner) != "" {
		marker, readErr := s.docs.ReadDeletionMarker(ctx, owner)
		if readErr != nil {
			return unavailable
		}
		if docstore.Blocks(marker != nil, marker[markerStatusField]) {
			return invalidAppKey()
		}
	}
	return nil
}

// InstalledApp loads a fresh app for a developer-key call without publishing a cache entry.
func (s *Store) InstalledApp(ctx context.Context, c apix.Call, id string) (appscatalog.App, error) {
	var zero appscatalog.App
	uid, err := tenant(c)
	if err != nil {
		return zero, err
	}
	if c.Principal().Class != apix.AuthDevAPIKey || c.Principal().RateKey != id+":"+uid {
		return zero, invalidAppKey()
	}
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return zero, err
	}
	var fields map[string]any
	found, err := s.docs.ReadGlobal(ctx, ref, &fields)
	if err != nil {
		return zero, err
	}
	if !found || len(fields) == 0 {
		return zero, missingRegistration()
	}
	visible, err := s.visible(ctx, c, fields, uid)
	if err != nil {
		return zero, err
	}
	if !visible {
		return zero, missingRegistration()
	}
	app, ok := appscatalog.BuildApp(appscatalog.Redact(fields))
	if !ok {
		return zero, &apix.Error{Status: 500, Reason: appscatalog.ReasonRecordMalformed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	enabled, err := s.redis.Do(ctx, "SISMEMBER", "users:"+uid+":enabled_plugins", id)
	if err != nil {
		return zero, signalsDown(err)
	}
	if enabled.Int == 0 {
		return zero, notInstalled()
	}
	return app, nil
}

// Python repairs missing expiry even when a full bucket refuses a request.
const reserveNotification = `
local n=tonumber(redis.call('GET',KEYS[1]) or '0')
local ttl=redis.call('TTL',KEYS[1])
local admitted=n<10
if admitted then n=redis.call('INCR',KEYS[1]) end
if n==1 or ttl<0 then redis.call('EXPIRE',KEYS[1],ARGV[1]);ttl=tonumber(ARGV[1]) end
return {admitted and 1 or 0,math.max(0,10-n),ttl}`

// ReserveNotification expires at the next UTC hour and does not count refusals.
func (s *Store) ReserveNotification(ctx context.Context, c apix.Call, app string) (map[string]string, error) {
	uid, err := tenant(c)
	if err != nil {
		return nil, err
	}
	if err = s.docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return nil, err
	}
	now := s.clock.Now().UTC()
	key := "rl:integration-notification:" + app + ":" + uid + ":" + now.Format("2006-01-02-15")
	result, err := s.redis.Do(ctx, "EVAL", reserveNotification, "1", key, redisx.Itoa(3600-now.Unix()%3600))
	if err != nil {
		return nil, signalsDown(err)
	}
	if len(result.Items) != 3 {
		return nil, appscatalog.ErrSignalsUnavailable
	}
	headers := map[string]string{"X-RateLimit-Limit": "10", "X-RateLimit-Remaining": redisx.Itoa(result.Items[1].Int), "X-RateLimit-Reset": redisx.Itoa(result.Items[2].Int)}
	if result.Items[0].Int == 0 {
		headers["Retry-After"] = headers["X-RateLimit-Reset"]
		return nil, &apix.Error{Status: 429, Reason: apix.ReasonRateLimited, Header: headers, Detail: "Rate limit exceeded. Maximum 10 notifications per hour."}
	}
	return headers, nil
}

func missingNotificationFields(in apix.Input) *apix.Error {
	var missing []apix.Issue
	for _, name := range []string{"message", "uid"} {
		if len(in.Query(name)) == 0 {
			missing = append(missing, apix.Issue{Type: "missing", Loc: []any{"query", name}, Msg: "Field required"})
		}
	}
	if len(missing) > 0 {
		return apix.Invalid(missing...)
	}
	return nil
}
