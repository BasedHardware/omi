package githubreleases

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Candidates reads evidence from the fixed release repository. The asset digest
// covers the exact response bytes, including whitespace.
type Candidates struct {
	client *http.Client
	token  string
	maxAge int64
}

// NewCandidates uses GitHub's release-asset redirect only for the second hop.
func NewCandidates(token string, age *string, transport http.RoundTripper) *Candidates {
	maxAge := int64(604800)
	if age != nil {
		value, err := strconv.ParseInt(strings.TrimSpace(*age), 10, 64)
		if err != nil {
			value = 0
		}
		maxAge = value
	}
	if transport == nil {
		transport = candidateTransport(defaultTimeout)
	}
	return &Candidates{token: token, maxAge: maxAge, client: &http.Client{Transport: transport, Timeout: installerTimeout, CheckRedirect: func(req *http.Request, via []*http.Request) error {
		if len(via) != 1 || via[0].URL.Host != "github.com" || req.URL.Scheme != "https" || req.URL.Host != "release-assets.githubusercontent.com" || req.URL.User != nil {
			return http.ErrUseLastResponse
		}
		req.Header.Del("Authorization")
		return nil
	}}}
}

func (c *Candidates) open(ctx context.Context, url string) io.ReadCloser {
	if c.token == "" || ctx.Err() != nil {
		return nil
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("X-GitHub-Api-Version", "2022-11-28")
	res, err := c.client.Do(req)
	if err != nil {
		return nil
	}
	if res.StatusCode != http.StatusOK {
		if err = res.Body.Close(); err != nil {
			return nil
		}
		return nil
	}
	return res.Body
}

func (c *Candidates) read(ctx context.Context, url string) []byte {
	ctx, cancel := context.WithTimeout(ctx, defaultTimeout)
	defer cancel()
	stream := c.open(ctx, url)
	if stream == nil {
		return nil
	}
	const maxBytes = 8 << 20
	raw, err := io.ReadAll(io.LimitReader(stream, maxBytes+1))
	if closeErr := stream.Close(); closeErr != nil || err != nil || len(raw) > maxBytes {
		return nil
	}
	return raw
}

func (c *Candidates) api(ctx context.Context, call apix.Call, path string) map[string]any {
	if call.Err() != nil {
		return nil
	}
	var result map[string]any
	if json.Unmarshal(c.read(ctx, DefaultBase+"/repos/"+DefaultRepository+"/"+path), &result) != nil {
		return nil
	}
	return result
}

var sourceSHA = regexp.MustCompile("^[a-f0-9]{40}$")

func (c *Candidates) merged(ctx context.Context, call apix.Call, tag string) string {
	ref := c.api(ctx, call, "git/ref/tags/"+tag)
	obj, ok := ref["object"].(map[string]any)
	if !ok {
		return ""
	}
	if obj["type"] == "tag" {
		sha, valid := obj["sha"].(string)
		if !valid || !sourceSHA.MatchString(sha) {
			return ""
		}
		nested := c.api(ctx, call, "git/tags/"+sha)
		obj, ok = nested["object"].(map[string]any)
		if !ok {
			return ""
		}
	}
	source, ok := obj["sha"].(string)
	if obj["type"] != "commit" || !ok || !sourceSHA.MatchString(source) {
		return ""
	}
	comparison := c.api(ctx, call, "compare/"+source+"...main")
	if comparison["status"] != "ahead" && comparison["status"] != "identical" {
		return ""
	}
	return source
}

// Signed verifies both published smoke reports before constructing the manifest.
func (c *Candidates) Signed(ctx context.Context, call apix.Call, tag string, now time.Time) (rules.Manifest, bool) {
	if !rules.CandidateTag(tag) {
		return rules.Manifest{}, false
	}
	release := c.api(ctx, call, "releases/tags/"+tag)
	candidate, ok := rules.PublishedCandidate(tag, release, now, c.maxAge)
	if !ok {
		return rules.Manifest{}, false
	}
	source := c.merged(ctx, call, tag)
	if source == "" || call.Err() != nil || !candidate.BindAssets(release["assets"]) {
		return rules.Manifest{}, false
	}
	reports := [2]string{rules.StableSmoke, rules.BetaSmoke}
	var data [2][]byte
	var wg sync.WaitGroup
	for i, name := range reports {
		wg.Go(func() {
			raw := c.read(ctx, candidate.AssetURL(name))
			sum := sha256.Sum256(raw)
			if candidate.Digest(name) == "sha256:"+hex.EncodeToString(sum[:]) {
				data[i] = raw
			}
		})
	}
	wg.Wait()
	if data[0] == nil || data[1] == nil || call.Err() != nil {
		return rules.Manifest{}, false
	}
	return candidate.SignedManifest(source, data[0], data[1])
}
