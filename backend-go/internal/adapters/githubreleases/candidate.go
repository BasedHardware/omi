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
	return &Candidates{token: token, maxAge: maxAge, client: &http.Client{Transport: transport, Timeout: defaultTimeout, CheckRedirect: func(req *http.Request, via []*http.Request) error {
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

// Signed checks a non-live candidate and binds both smoke reports to the merged commit.
func (c *Candidates) Signed(ctx context.Context, call apix.Call, tag string, now time.Time, emergency bool) (rules.Manifest, bool) {
	if !rules.CandidateTag(tag) {
		return rules.Manifest{}, false
	}
	release := c.api(ctx, call, "releases/tags/"+tag)
	candidate, ok := rules.PublishedCandidate(tag, release, now, c.maxAge, emergency)
	if !ok {
		return rules.Manifest{}, false
	}
	source := c.merged(ctx, call, tag)
	if call.Err() != nil || source == "" || !candidate.BindAssets(release["assets"]) {
		return rules.Manifest{}, false
	}
	if emergency {
		return c.emergency(ctx, call, &candidate, source)
	}
	var stable, beta []byte
	var wg sync.WaitGroup
	wg.Go(func() { stable = c.read(ctx, candidate.AssetURL(rules.StableSmoke)) })
	wg.Go(func() { beta = c.read(ctx, candidate.AssetURL(rules.BetaSmoke)) })
	wg.Wait()
	for name, data := range map[string][]byte{rules.StableSmoke: stable, rules.BetaSmoke: beta} {
		sum := sha256.Sum256(data)
		if candidate.Digest(name) != "sha256:"+hex.EncodeToString(sum[:]) {
			return rules.Manifest{}, false
		}
	}
	return candidate.SignedManifest(source, stable, beta)
}

// The emergency workflow binds the full installer bytes, including both large archives.
func (c *Candidates) emergency(ctx context.Context, call apix.Call, candidate *rules.Candidate, source string) (rules.Manifest, bool) {
	valid := true
	for _, name := range []string{"Omi.zip", "omi.dmg"} {
		if call.Err() != nil {
			return rules.Manifest{}, false
		}
		stream := c.open(ctx, candidate.AssetURL(name))
		if stream == nil {
			return rules.Manifest{}, false
		}
		hash := sha256.New()
		_, err := io.Copy(hash, stream)
		if closeErr := stream.Close(); closeErr != nil || err != nil {
			return rules.Manifest{}, false
		}
		if "sha256:"+hex.EncodeToString(hash.Sum(nil)) != candidate.Digest(name) {
			valid = false
		}
	}
	if call.Err() != nil {
		return rules.Manifest{}, false
	}
	smoke := c.read(ctx, candidate.AssetURL(rules.StableSmoke))
	sum := sha256.Sum256(smoke)
	if !valid || "sha256:"+hex.EncodeToString(sum[:]) != candidate.Digest(rules.StableSmoke) {
		return rules.Manifest{}, false
	}
	return candidate.SignedManifest(source, smoke, nil)
}
