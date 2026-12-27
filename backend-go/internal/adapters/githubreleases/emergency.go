package githubreleases

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Emergency verifies the installer bytes as well as the structural smoke report.
func (c *Candidates) Emergency(ctx context.Context, call apix.Call, tag string, now time.Time) (rules.Manifest, bool) {
	if !rules.CandidateTag(tag) {
		return rules.Manifest{}, false
	}
	release := c.api(ctx, call, "releases/tags/"+tag)
	candidate, ok := rules.EmergencyCandidate(tag, release, now, c.maxAge)
	if !ok {
		return rules.Manifest{}, false
	}
	source := c.merged(ctx, call, tag)
	if call.Err() != nil || source == "" || !candidate.BindAssets(release["assets"]) {
		return rules.Manifest{}, false
	}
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
		const maxInstallerBytes = 1 << 30
		n, err := io.Copy(hash, io.LimitReader(stream, maxInstallerBytes+1))
		if closeErr := stream.Close(); closeErr != nil || err != nil || n > maxInstallerBytes {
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
