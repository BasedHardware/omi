package appsstore

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// InstallApp reads the app and rank eligibility in the same snapshot.
func (s *Store) InstallApp(ctx context.Context, c apix.Call, id string) (appscatalog.App, bool, error) {
	var app appscatalog.App
	ref, pathErr := docstore.Doc(appsCollection, id)
	if pathErr != nil {
		return app, false, appscatalog.ErrAppMalformed
	}
	counted := false
	uid := c.Tenant()
	readErr := s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		row, err := viewerApp(tx, ref, uid)
		if err != nil {
			return err
		}
		var valid bool
		app, valid = appscatalog.BuildApp(appscatalog.Redact(row))
		if !valid {
			return appscatalog.ErrAppMissing
		}
		if !app.Approved || app.Private || row["uid"] == uid {
			return nil
		}
		tester, err := docstore.Doc(testersCollection, uid)
		if err != nil {
			return err
		}
		found, err := tx.Get(tester, &struct{}{})
		counted = !found
		return err
	})
	return app, counted, readErr
}

// Keep the conditional counter transitions identical to database/marketplace_installs.py.
const enableInstall = `
local added = redis.call('SADD', KEYS[1], ARGV[1])
if added == 1 and ARGV[3] == '1' then
    redis.call('SADD', KEYS[2], ARGV[2])
    redis.call('INCR', KEYS[3])
end
return added
`
const disableInstall = `
local removed = redis.call('SREM', KEYS[1], ARGV[1])
if removed == 1 and redis.call('SREM', KEYS[2], ARGV[2]) == 1 then
    redis.call('DECR', KEYS[3])
end
return removed
`

// Membership rechecks the account after a setup probe. The script runs once,
// outside Firestore retries, and returns the first SADD or SREM result.
func (s *Store) Membership(ctx context.Context, c apix.Call, id string, enable, counted bool) (bool, error) {
	uid := c.Tenant()
	if err := s.docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return false, err
	}
	script, rank := disableInstall, "0"
	if enable {
		script = enableInstall
	}
	if counted {
		rank = "1"
	}
	result, err := s.redis.Do(ctx, "EVAL", script, "3", "users:"+uid+":enabled_plugins", "plugins:"+id+":counted_installs", "plugins:"+id+":installs", id, uid, rank)
	if err != nil {
		return false, signalsDown(err)
	}
	return result.Int != 0, nil
}

// PublicTransport pins each app request to checked addresses without proxies or connection reuse.
func PublicTransport() *http.Transport {
	return &http.Transport{DialContext: safehttp.PublicDial(net.DefaultResolver, &net.Dialer{Timeout: 2 * time.Second}), DisableKeepAlives: true}
}

// SetupTransport sends one request through the pinned transport or a local replay transport.
func SetupTransport(tr http.RoundTripper) appscatalog.SetupProbe {
	slots := make(chan struct{}, 64)
	return func(ctx context.Context, call apix.Call, target string) (map[string]any, error) {
		uid, err := tenant(call)
		if err != nil {
			return nil, err
		}
		return checkSetup(ctx, tr, slots, uid, target)
	}
}

func checkSetup(ctx context.Context, tr http.RoundTripper, slots chan struct{}, uid, target string) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil || req.URL.Hostname() == "" || (req.URL.Scheme != "http" && req.URL.Scheme != "https") {
		return nil, appscatalog.ErrSetupURL
	}
	req.URL.RawQuery = setupQuery(req.URL.RawQuery, uid)
	select {
	case slots <- struct{}{}:
		defer func() { <-slots }()
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	resp, err := tr.RoundTrip(req)
	if err != nil {
		var dns *net.DNSError
		if errors.Is(err, safehttp.ErrUnsafeAddress) || errors.As(err, &dns) {
			return nil, appscatalog.ErrSetupURL
		}
		return nil, err
	}

	if resp.StatusCode != http.StatusOK {
		return nil, errors.Join(errors.New("setup unavailable"), resp.Body.Close())
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, (1<<20)+1))
	if err = errors.Join(err, resp.Body.Close()); err != nil {
		return nil, err
	}
	var value any
	if len(data) > 1<<20 || json.Unmarshal(data, &value) != nil {
		return map[string]any{}, nil
	}
	obj, ok := value.(map[string]any)
	if !ok {
		return map[string]any{}, nil
	}
	return obj, nil
}

func setupQuery(raw, uid string) string {
	var fields []string
	for part := range strings.SplitSeq(raw, "&") {
		name, _, _ := strings.Cut(part, "=")
		decoded, err := url.QueryUnescape(name)
		if part != "" && (err != nil || decoded != "uid") {
			fields = append(fields, part)
		}
	}
	return strings.Join(append(fields, "uid="+url.QueryEscape(uid)), "&")
}
