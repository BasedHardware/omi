// Package githubreleases reads the release list of the Omi repository from the GitHub API.
//
// It is the only outbound call on the public update routes, so it is bounded three ways: a
// page cap, a per-call timeout, and a circuit breaker that stops asking a failing GitHub.
// It never decides what a failed read means for a caller: it reports the outcome as a
// rules.Fetch and the release-list plan in the updates unit decides what to serve.
package githubreleases

import (
	"context"
	"encoding/json"
	"errors"
	"net/url"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	// DefaultBase is the GitHub API origin.
	DefaultBase = "https://api.github.com"
	// DefaultRepository is the repository whose releases carry firmware and desktop builds.
	DefaultRepository = "BasedHardware/omi"
	// pageSize is GitHub's maximum; a shorter page is the last one.
	pageSize       = 100
	defaultTimeout = 15 * time.Second
)

// Config says where GitHub is and how it is called.
type Config struct {
	// Base is the API origin; DefaultBase when empty.
	Base string
	// Repository is "owner/name"; DefaultRepository when empty.
	Repository string
	// Token is sent as a bearer token when set. Without one GitHub's anonymous limit applies.
	Token string
	// Timeout bounds one page. Default 15 s.
	Timeout time.Duration
}

// Client reads releases. It is safe for concurrent use.
type Client struct {
	http     *httpx.Client
	breakers *safehttp.Breakers
	target   string
	path     string
	token    string
}

// New returns a client. breakers is shared by the process so that every caller of one
// GitHub sees the same breaker.
func New(cfg Config, breakers *safehttp.Breakers, c clock.Clock) (*Client, error) {
	if breakers == nil || c == nil {
		return nil, errors.New("githubreleases: breakers and a clock are required")
	}
	if cfg.Base == "" {
		cfg.Base = DefaultBase
	}
	if cfg.Repository == "" {
		cfg.Repository = DefaultRepository
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = defaultTimeout
	}
	client, err := httpx.New(cfg.Base, 0, cfg.Timeout, c)
	if err != nil {
		return nil, err
	}
	path := "/repos/" + cfg.Repository + "/releases"
	return &Client{http: client, breakers: breakers, target: cfg.Base + path, path: path, token: cfg.Token}, nil
}

// Close releases idle connections.
func (c *Client) Close() { c.http.Close() }

// List reads every page of the release list, newest first, and keeps the releases whose tag
// keep accepts. A page that does not arrive makes the refresh rules.FetchFailed, carrying what
// the earlier pages kept. A malformed page or release fails the entire refresh.
//
// CLEANUP-NOTE: live is apix.Call's Err method. Replace the parameter type with apix.Call
// when internal/platform/apix is published, so the client satisfies the unit's port directly.
func (c *Client) List(ctx context.Context, live interface{ Err() error }, keep func(tag string) bool) rules.Refresh {
	if !c.breakers.Allow(c.target) {
		return rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseBreakerOpen}
	}
	var kept []json.RawMessage
	pages, lastFull := 0, false
	for pages < rules.ReleaseListMaxPages {
		if live.Err() != nil || ctx.Err() != nil {
			c.breakers.Release(c.target)
			return rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseCancelled}
		}
		page, cause := c.page(ctx, pages+1)
		if cause != rules.CauseNone && (live.Err() != nil || ctx.Err() != nil) {
			// The request ended while the page was in flight: its own end, not GitHub's fault,
			// and nothing it read is served (panel F1/F3, #28742).
			c.breakers.Release(c.target)
			return rules.Refresh{Outcome: rules.FetchFailed, Cause: rules.CauseCancelled}
		}
		if cause != rules.CauseNone {
			c.breakers.Failure(c.target)
			return rules.Refresh{Outcome: rules.FetchFailed, Raw: kept, Cause: cause}
		}
		matches, valid := matchingReleases(page, keep)
		if !valid {
			c.breakers.Failure(c.target)
			return rules.Refresh{Outcome: rules.FetchFailed, Raw: kept, Cause: rules.CauseNotJSON}
		}
		pages++
		kept = append(kept, matches...)
		lastFull = len(page) >= pageSize
		if !lastFull {
			break
		}
	}
	c.breakers.Success(c.target)
	outcome := rules.ClassifyPages(false, pages, lastFull, len(kept))
	if outcome == rules.FetchEmpty {
		kept = nil
	}
	return rules.Refresh{Outcome: outcome, Raw: kept}
}

// ByTag reads one release by its exact tag. found is false when GitHub has none or did not answer.
func (c *Client) ByTag(ctx context.Context, tag string) (release json.RawMessage, found bool) {
	if !c.breakers.Allow(c.target) {
		return nil, false
	}
	fault := c.http.Do(ctx, httpx.Request{
		Method: "GET", Path: c.path + "/tags/" + url.PathEscape(tag), Out: &release, Header: c.headers(),
	})
	switch {
	case fault == nil:
		c.breakers.Success(c.target)
		var fields map[string]json.RawMessage
		if json.Unmarshal(release, &fields) != nil || len(fields) == 0 {
			return nil, false
		}
		return release, true
	case ctx.Err() != nil:
		c.breakers.Release(c.target)
	case fault.Kind == httpx.FaultStatus && fault.Status == 404:
		c.breakers.Success(c.target) // GitHub answered: there is no such release
	default:
		c.breakers.Failure(c.target)
	}
	return nil, false
}

func (c *Client) page(ctx context.Context, number int) ([]json.RawMessage, rules.FetchCause) {
	var body json.RawMessage
	fault := c.http.Do(ctx, httpx.Request{
		Method: "GET",
		Path:   c.path + "?per_page=" + strconv.Itoa(pageSize) + "&page=" + strconv.Itoa(number),
		Out:    &body,
		Header: c.headers(),
	})
	if fault == nil {
		var page []json.RawMessage
		if json.Unmarshal(body, &page) != nil || page == nil {
			return nil, rules.CauseNotJSON
		}
		return page, rules.CauseNone
	}
	switch fault.Kind {
	case httpx.FaultDecode:
		return nil, rules.CauseNotJSON
	case httpx.FaultStatus:
		if fault.Status == 403 || fault.Status == 429 {
			return nil, rules.CauseRateLimited
		}
		return nil, rules.CauseStatus
	case httpx.FaultTransport, httpx.FaultEncode:
		return nil, rules.CauseTransport
	}
	return nil, rules.CauseTransport
}

// Reject the whole page if any item lacks a string tag. Otherwise a partial
// list could replace the last good firmware list for 24 hours.
func matchingReleases(page []json.RawMessage, keep func(string) bool) ([]json.RawMessage, bool) {
	var matches []json.RawMessage
	for _, raw := range page {
		var release struct {
			Tag *string `json:"tag_name"`
		}
		if err := json.Unmarshal(raw, &release); err != nil || release.Tag == nil {
			return nil, false
		}
		if keep(*release.Tag) {
			matches = append(matches, raw)
		}
	}
	return matches, true
}

func (c *Client) headers() map[string]string {
	header := map[string]string{"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
	if c.token != "" {
		header["Authorization"] = "Bearer " + c.token
	}
	return header
}
