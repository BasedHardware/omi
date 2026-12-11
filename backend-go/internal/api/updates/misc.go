package updates

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type previewRequest struct {
	slug string
	// sourceSHA is "" for the current preview of the slug.
	sourceSHA string
	immutable bool
}

func decodePreview(immutable bool) func(apix.Input) (previewRequest, *apix.Error) {
	return func(in apix.Input) (previewRequest, *apix.Error) {
		// A slug or digest that is not well formed names nothing: 404, as Python answers.
		slug, refusal := rules.PreviewSlug(in.Path("slug"))
		if refusal != nil {
			return previewRequest{}, notFound(ReasonPreviewNotFound, "Preview not found")
		}
		req := previewRequest{slug: slug, immutable: immutable}
		if immutable {
			sha, refusal := rules.PreviewSourceSHA(in.Path("source_sha"))
			if refusal != nil {
				return previewRequest{}, notFound(ReasonPreviewNotFound, "Preview not found")
			}
			req.sourceSHA = sha
		}
		return req, nil
	}
}

// preview serves the landing page of a published preview.
func (u unit) preview(ctx context.Context, call apix.Call, req previewRequest) (page, error) {
	var manifest rules.PreviewManifest
	var found bool
	var err error
	if req.immutable {
		manifest, found, err = u.ports.Previews.Immutable(ctx, call, req.slug, req.sourceSHA)
	} else {
		manifest, found, err = u.ports.Previews.Current(ctx, call, req.slug)
	}
	if err != nil {
		if call.Err() != nil {
			return page{}, err
		}
		return page{}, &apix.Error{Status: 500, Reason: ReasonStoreUnavailable, Detail: "Internal Server Error"}
	}
	if !found {
		return page{}, notFound(ReasonPreviewNotFound, "Preview not found")
	}
	return page{contentType: contentHTML, cacheControl: "no-store", body: rules.PreviewLanding(manifest)}, nil
}

type policyRequest struct {
	platform     rules.Platform
	currentBuild *int64
}

func decodePolicy(in apix.Input) (policyRequest, *apix.Error) {
	q := query{in: in}
	req := policyRequest{
		platform:     rules.Platform(q.oneOf("platform", "macos", "macos", "windows", "linux")),
		currentBuild: q.build("current_build"),
	}
	return req, q.refused()
}

// policy serves the update banner policy. A policy document that cannot be read is the
// default (inactive) policy: the banner only speeds up a manual recovery, and the appcast
// and the download page do not depend on it.
func (u unit) policy(ctx context.Context, call apix.Call, req policyRequest) (rules.Policy, error) {
	policy := rules.DefaultPolicy()
	doc, exists, err := u.ports.Policies.Document(ctx, call)
	if err != nil && call.Err() != nil {
		return rules.Policy{}, err
	}
	if err == nil {
		policy = rules.PolicyFor(doc, exists, req.currentBuild, req.platform)
	}
	return rules.OverlayNotice(policy, req.platform, u.ports.Notices.Current(ctx, call), u.ports.Clock.Now()), nil
}

// policyWire is DesktopUpdatePolicyResponse.
type policyWire struct {
	ID           string   `json:"id"`
	Active       bool     `json:"active"`
	Severity     string   `json:"severity"`
	MaximumBuild *int64   `json:"maximum_build_number"`
	LatestBuild  *int64   `json:"latest_build_number"`
	Title        *string  `json:"title"`
	Message      *string  `json:"message"`
	CTAText      string   `json:"cta_text"`
	DownloadURL  string   `json:"download_url"`
	CanDismiss   bool     `json:"can_dismiss"`
	Platforms    []string `json:"platforms"`
}

func encodePolicy(policy rules.Policy) apix.Output {
	wire := policyWire{
		ID: policy.ID, Active: policy.Active, Severity: policy.Severity, MaximumBuild: policy.MaximumBuild,
		LatestBuild: policy.LatestBuild, Title: nullable(policy.Title), Message: nullable(policy.Message),
		CTAText: policy.CTAText, DownloadURL: policy.DownloadURL, CanDismiss: policy.CanDismiss,
	}
	if policy.HasPlatforms {
		wire.Platforms = policy.Platforms
		if wire.Platforms == nil {
			wire.Platforms = []string{}
		}
	}
	return apix.Output{Body: wire}
}

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

// clearCache removes the live copies of the desktop release list and of every channel
// pointer. Last-known-good copies are kept: they are what an incident recovers with.
func (u unit) clearCache(ctx context.Context, call apix.Call, _ struct{}) (struct{}, error) {
	if err := u.ports.Releases.ClearDesktop(ctx, call); err != nil {
		if call.Err() != nil {
			return struct{}{}, err
		}
		return struct{}{}, &apix.Error{Status: 500, Reason: ReasonCacheClearFailed, Detail: "Internal Server Error"}
	}
	return struct{}{}, nil
}

// clearWire is ClearCacheResponse.
type clearWire struct {
	Success bool   `json:"success"`
	Message string `json:"message"`
}

func encodeCleared(struct{}) apix.Output {
	return apix.Output{Body: clearWire{Success: true, Message: "Desktop releases cache cleared successfully"}}
}
