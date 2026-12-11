package githubreleases

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	maxSmokeBytes     = 1 << 20
	maxInstallerBytes = 512 << 20
	assetHost         = "release-assets.githubusercontent.com"
)

// Evidence checks the immutable GitHub release and signed-smoke assets used by Beta.
type Evidence struct {
	api       *Client
	assets    *http.Client
	assetStub string
	clock     clock.Clock
	maxAge    time.Duration
}

// NewEvidence binds evidence to the same GitHub API client as release listings. An
// explicit loopback stub replaces both origins for offline replay.
func NewEvidence(api *Client, loopbackStub string, c clock.Clock, maxAge time.Duration) (*Evidence, error) {
	if api == nil || c == nil {
		return nil, errors.New("githubreleases: API client and clock are required")
	}
	dialer := &net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}
	dial := safehttp.PublicDial(net.DefaultResolver, dialer)
	if loopbackStub != "" {
		u, err := url.Parse(loopbackStub)
		if err != nil {
			return nil, errors.New("githubreleases: invalid asset stub")
		}
		ip, err := netip.ParseAddr(u.Hostname())
		if err != nil || !ip.IsLoopback() || u.Scheme != "http" || u.User != nil || u.Path != "" || u.RawQuery != "" || u.Fragment != "" {
			return nil, errors.New("githubreleases: asset stub must be a literal loopback origin")
		}
		dial = dialer.DialContext
	}
	client := &http.Client{
		Transport: &http.Transport{
			DialContext: dial, TLSHandshakeTimeout: 10 * time.Second, ResponseHeaderTimeout: 10 * time.Second,
			IdleConnTimeout: 30 * time.Second, MaxIdleConns: 4, ForceAttemptHTTP2: true,
		},
		Timeout:       defaultTimeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	return &Evidence{api: api, assets: client, assetStub: loopbackStub, clock: c, maxAge: maxAge}, nil
}

// Close releases unused connections.
func (e *Evidence) Close() { e.assets.CloseIdleConnections() }

// Signed independently verifies the normal Beta candidate.
func (e *Evidence) Signed(ctx context.Context, call apix.Call, tag string) (rules.Manifest, error) {
	return e.manifest(ctx, call, tag, false)
}

// Emergency additionally hashes the installer bytes and preserves the emergency evidence tier.
func (e *Evidence) Emergency(ctx context.Context, call apix.Call, tag string) (rules.Manifest, error) {
	return e.manifest(ctx, call, tag, true)
}

func (e *Evidence) manifest(ctx context.Context, call apix.Call, tag string, emergency bool) (rules.Manifest, error) {
	if e.maxAge <= 0 || e.api.token == "" || !rules.CandidateTag(tag) {
		return rules.Manifest{}, rules.ErrCandidateEvidence
	}
	now := e.clock.Now()
	var release rules.CandidateRelease
	if err := e.get(ctx, call, "releases/tags/"+url.PathEscape(tag), &release); err != nil {
		return rules.Manifest{}, err
	}
	candidate, err := rules.InspectCandidate(release, tag, emergency, now, e.maxAge)
	if err != nil {
		return rules.Manifest{}, err
	}
	source, err := e.mergedSource(ctx, call, tag)
	if err != nil {
		return rules.Manifest{}, err
	}
	smoke := map[string][]byte{}
	for _, asset := range candidate.Downloads() {
		if err := call.Err(); err != nil {
			return rules.Manifest{}, err
		}
		raw, err := e.download(ctx, asset)
		if err != nil {
			return rules.Manifest{}, err
		}
		if rules.SmokeAsset(asset.Name) {
			smoke[asset.Name] = raw
		}
	}
	return candidate.Manifest(source, smoke)
}

type gitObject struct {
	Type string `json:"type"`
	SHA  string `json:"sha"`
}

type gitReference struct {
	Object gitObject `json:"object"`
}

func (e *Evidence) mergedSource(ctx context.Context, call apix.Call, tag string) (string, error) {
	var ref gitReference
	if err := e.get(ctx, call, "git/ref/tags/"+url.PathEscape(tag), &ref); err != nil {
		return "", err
	}
	if ref.Object.Type == "tag" && rules.CandidateSourceSHA(ref.Object.SHA) {
		var annotated gitReference
		if err := e.get(ctx, call, "git/tags/"+ref.Object.SHA, &annotated); err != nil {
			return "", err
		}
		ref = annotated
	}
	if ref.Object.Type != "commit" || !rules.CandidateSourceSHA(ref.Object.SHA) {
		return "", rules.ErrCandidateEvidence
	}
	var comparison struct {
		Status string `json:"status"`
	}
	if err := e.get(ctx, call, "compare/"+ref.Object.SHA+"...main", &comparison); err != nil {
		return "", err
	}
	if comparison.Status != "ahead" && comparison.Status != "identical" {
		return "", rules.ErrCandidateEvidence
	}
	return ref.Object.SHA, nil
}

func (e *Evidence) get(ctx context.Context, call apix.Call, path string, out any) error {
	if err := call.Err(); err != nil {
		return err
	}
	root := strings.TrimSuffix(e.api.path, "/releases")
	if e.api.http.Do(ctx, httpx.Request{
		Method: "GET", Path: root + "/" + path, Out: out, Header: e.api.headers(),
	}) != nil {
		return rules.ErrCandidateEvidence
	}
	return nil
}

func (e *Evidence) fetchAsset(ctx context.Context, target string) (*http.Response, error) {
	if e.assetStub != "" {
		path, ok := strings.CutPrefix(target, "https://github.com")
		if !ok {
			return nil, rules.ErrCandidateEvidence
		}
		target = e.assetStub + path
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return nil, err
	}
	for name, value := range e.api.headers() {
		req.Header.Set(name, value)
	}
	response, err := e.assets.Do(req)
	if err != nil {
		return nil, err
	}
	switch response.StatusCode {
	case http.StatusMovedPermanently, http.StatusFound, http.StatusSeeOther, http.StatusTemporaryRedirect, http.StatusPermanentRedirect:
		location, locErr := url.Parse(response.Header.Get("Location"))
		if closeErr := response.Body.Close(); closeErr != nil {
			return nil, closeErr
		}
		if locErr != nil || location.Scheme != "https" || location.Host != assetHost || location.User != nil {
			return nil, rules.ErrCandidateEvidence
		}
		// The redirected request carries no headers from the authenticated first hop.
		redirect, buildErr := http.NewRequestWithContext(ctx, http.MethodGet, location.String(), nil)
		if buildErr != nil {
			return nil, buildErr
		}
		return e.assets.Do(redirect)
	default:
		return response, nil
	}
}

func (e *Evidence) download(ctx context.Context, asset rules.CandidateAsset) (data []byte, err error) {
	response, err := e.fetchAsset(ctx, asset.URL)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, response.Body.Close()) }()
	if response.StatusCode != http.StatusOK {
		return nil, rules.ErrCandidateEvidence
	}
	sum := sha256.New()
	var raw bytes.Buffer
	var output io.Writer = sum
	limit := int64(maxInstallerBytes)
	if rules.SmokeAsset(asset.Name) {
		limit, output = maxSmokeBytes, io.MultiWriter(sum, &raw)
	}
	n, err := io.Copy(output, io.LimitReader(response.Body, limit+1))
	if err != nil || n > limit || "sha256:"+hex.EncodeToString(sum.Sum(nil)) != asset.Digest {
		return nil, rules.ErrCandidateEvidence
	}
	return raw.Bytes(), nil
}
