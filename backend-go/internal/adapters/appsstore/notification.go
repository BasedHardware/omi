package appsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Python repairs missing expiry even when a full bucket refuses a request.
const reserveNotification = `
local n=tonumber(redis.call('GET',KEYS[1]) or '0')
local ttl=redis.call('TTL',KEYS[1])
local admitted=n<10
if admitted then n=redis.call('INCR',KEYS[1]) end
if n==1 or ttl<0 then redis.call('EXPIRE',KEYS[1],ARGV[1]);ttl=tonumber(ARGV[1]) end
return {admitted and 1 or 0,math.max(0,10-n),ttl}`

// ReserveNotification expires at the next UTC hour and does not count refusals.
func (s *Store) ReserveNotification(ctx context.Context, c apix.Call, id string) (appscatalog.App, map[string]string, error) {
	uid, err := tenant(c)
	if err != nil {
		return appscatalog.App{}, nil, err
	}
	state, ok := ctx.Value(appKey{}).(*appAdmission)
	if !ok || !state.notice || state.uid != uid || state.app == nil || c.Principal().Class != apix.AuthDevAPIKey || c.Principal().RateKey != id+":"+uid {
		return appscatalog.App{}, nil, invalidAppKey()
	}
	app := *state.app
	state.app = nil
	headers, err := s.reserve(ctx, uid, app.ID)
	return app, headers, err
}

func (s *Store) reserve(ctx context.Context, uid, app string) (map[string]string, error) {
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
