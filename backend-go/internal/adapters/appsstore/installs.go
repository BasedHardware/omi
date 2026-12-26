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

// Membership rechecks the fence after a potentially slow setup request.
// Keep Redis outside the retryable transaction to preserve SADD/SREM's first result.
func (s *Store) Membership(ctx context.Context, c apix.Call, id string, enable bool) (bool, error) {
	return s.membership(ctx, c, id, enable)
}
func (s *Store) membership(ctx context.Context, c docstore.Live, id string, enable bool) (bool, error) {
	uid, err := tenant(c)
	if err != nil {
		return false, err
	}
	if err = s.docs.Fenced(ctx, c, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return false, err
	}
	cmd := "SREM"
	if enable {
		cmd = "SADD"
	}
	v, err := s.redis.Do(ctx, cmd, "users:"+uid+":enabled_plugins", id)
	if err != nil {
		return false, signalsDown(err)
	}
	return v.Int != 0, nil
}

// CountInstall keeps Python's signed counter even when the original count expired.
func (s *Store) CountInstall(ctx context.Context, c apix.Call, id string, enable bool) error {
	return s.countInstall(ctx, c, id, enable)
}
func (s *Store) countInstall(ctx context.Context, c docstore.Live, id string, enable bool) error {
	if _, err := tenant(c); err != nil {
		return err
	}
	cmd := "DECR"
	if enable {
		cmd = "INCR"
	}
	if _, err := s.redis.Do(ctx, cmd, "plugins:"+id+":installs"); err != nil {
		return signalsDown(err)
	}
	return nil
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
		return checkSetup(ctx, tr, slots, uid, target, false)
	}
}

var errSetupBody = errors.New("invalid setup response")

func checkSetup(ctx context.Context, tr http.RoundTripper, slots chan struct{}, uid, target string, oauth bool) (map[string]any, error) {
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

	if resp.StatusCode != http.StatusOK && (!oauth || resp.StatusCode < 200 || resp.StatusCode >= 300) {
		return nil, errors.Join(errors.New("setup unavailable"), resp.Body.Close())
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, (1<<20)+1))
	if err = errors.Join(err, resp.Body.Close()); err != nil {
		return nil, err
	}
	var value any
	if len(data) > 1<<20 || json.Unmarshal(data, &value) != nil {
		if oauth {
			return nil, errSetupBody
		}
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
