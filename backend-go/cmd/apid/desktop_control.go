package main

import (
	"context"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopControl() (apix.Unit, error) {
	if b.docs == nil {
		return updates.Control(nil, nil, nil, clock.System{}, "", ""), nil
	}
	cache, err := updatesstore.NewPointerCache(b.redis, clock.System{}, b.namespace, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	source := githubreleases.NewCandidates(os.Getenv("GITHUB_TOKEN"), optionalEnv("BETA_CANDIDATE_MAX_AGE_SECONDS"), nil)
	return updates.Control(updatesstore.NewDocuments(b.docs), updatesstore.NewPublisher(b.docs, cache), source, clock.System{}, os.Getenv("BETA_PROMOTION_TOKEN"), os.Getenv("DESKTOP_PREVIEW_PUBLISH_KEY")), nil
}

func (a registryAdmin) desktopAdmin(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	_, disabled := a.Authenticator.(denyAdmin)
	return updates.ControlAdmin(a.Authenticator, disabled).Authenticate(ctx, class, in)
}

func desktopAdminRoute(path string) bool {
	return path == "/v2/desktop/beta/admission" || path == "/v2/desktop/channels/promote" || path == "/v2/desktop/beta/breakglass"
}
