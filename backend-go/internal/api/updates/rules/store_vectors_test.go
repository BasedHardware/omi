package rules_test

import (
	"crypto/sha256"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

func TestManifestContractRefusesWhatPythonRefusesWithTheSameDetail(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Manifests {
		manifest, refusal := rules.ValidateManifest(document(t, c.Manifest))
		if c.Want.OK {
			if refusal != nil {
				t.Errorf("%s: refused (%s), Python accepts", c.Name, refusal.Rule)
				continue
			}
			if got := manifest.Canonical(true); got != c.Want.ASCII {
				t.Errorf("%s: canonical ASCII\n got  %s\n want %s", c.Name, got, c.Want.ASCII)
			}
			if got := manifest.Canonical(false); got != c.Want.UTF8 {
				t.Errorf("%s: canonical UTF-8\n got  %s\n want %s", c.Name, got, c.Want.UTF8)
			}
			continue
		}
		if refusal == nil {
			t.Errorf("%s: accepted, Python refuses with %s", c.Name, c.Want.Refused)
		} else if refusal.Refusal.Detail() != c.Want.Refused {
			t.Errorf("%s: refused as %s (%s), Python %s", c.Name, refusal.Refusal.Detail(), refusal.Rule, c.Want.Refused)
		}
	}
}

func TestCanonicalJSONIsPythonsSortedCompactEncoding(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Canonical {
		doc := document(t, c.Doc)
		if got, ok := rules.CanonicalJSON(doc, true); !ok || got != c.ASCII {
			t.Errorf("ascii: got %s, Python %s", got, c.ASCII)
		}
		if got, ok := rules.CanonicalJSON(doc, false); !ok || got != c.UTF8 {
			t.Errorf("utf8: got %s, Python %s", got, c.UTF8)
		}
	}
	if _, ok := rules.CanonicalJSON(map[string]any{"f": 1.5}, true); ok {
		t.Error("a floating-point value must not be canonical")
	}
}

func deref[T any](p *T) any {
	if p == nil {
		return nil
	}
	return *p
}

func identityOf(slug string) string { return rules.PreviewIdentity(sha256.Sum256([]byte(slug))) }

func TestPreviewManifestsNormaliseAndRenderAsPython(t *testing.T) {
	t.Parallel()
	v := load(t).Previews
	for _, c := range v.Identities {
		if got := identityOf(c.Slug); got != c.Identity {
			t.Errorf("identity of %q = %q, Python %q", c.Slug, got, c.Identity)
		}
	}
	for _, c := range v.Cases {
		manifest, refusal := rules.NormalizePreview(document(t, c.Doc), identityOf)
		if c.Want.Refused != "" {
			if refusal == nil || refusal.Refusal.Detail() != c.Want.Refused {
				t.Errorf("%s: got %v, Python refuses %s", c.Name, refusal, c.Want.Refused)
			}
			continue
		}
		if refusal != nil {
			t.Errorf("%s: refused (%s), Python accepts", c.Name, refusal.Rule)
			continue
		}
		if got := manifest.Fields(); !sameJSON(t, got, c.Want.OK) {
			t.Errorf("%s: fields\n got  %v\n want %v", c.Name, got, c.Want.OK)
		}
		page := rules.PreviewLanding(manifest)
		if c.Want.Landing != nil && page != *c.Want.Landing {
			t.Errorf("%s: landing page differs: %s", c.Name, firstDifference(page, *c.Want.Landing))
		}
		if !c.Want.Digest.matches(page) {
			t.Errorf("%s: landing page digest differs from Python", c.Name)
		}
	}
}

func optionalInt(n *int64) any {
	if n == nil {
		return nil
	}
	return float64(*n)
}

func policyWire(p rules.Policy) map[string]any {
	var platforms any
	if p.HasPlatforms {
		platforms = toAny(p.Platforms)
	}
	return map[string]any{
		"id": p.ID, "active": p.Active, "severity": p.Severity, "maximum_build_number": optionalInt(p.MaximumBuild),
		"latest_build_number": optionalInt(p.LatestBuild), "title": nullable(p.Title), "message": nullable(p.Message),
		"cta_text": p.CTAText, "download_url": p.DownloadURL, "can_dismiss": p.CanDismiss, "platforms": platforms,
	}
}

func TestUpdatePolicyIsDecidedAsPythonForEveryDocumentPlatformAndBuild(t *testing.T) {
	t.Parallel()
	v := load(t)
	for _, c := range v.Policies {
		doc := document(t, v.PolicyDocs[c.Doc])
		got := policyWire(rules.PolicyFor(doc, doc != nil, c.CurrentBuild, rules.Platform(c.Platform)))
		if !sameJSON(t, got, c.Want) {
			t.Errorf("%s %s build=%v:\n got  %v\n want %v", c.Name, c.Platform, deref(c.CurrentBuild), got, c.Want)
		}
	}
}
