package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopPublishers() (apix.Unit, error) {
	if b.docs == nil {
		return updates.DesktopPublishers(nil, nil, nil, clock.System{}, "", ""), nil
	}
	wall := clock.System{}
	cache, err := updatesstore.NewPointerCache(b.redis, wall, b.namespace, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	source := githubreleases.NewCandidates(os.Getenv("GITHUB_TOKEN"), optionalEnv("BETA_CANDIDATE_MAX_AGE_SECONDS"), nil)
	return updates.DesktopPublishers(updatesstore.NewDocuments(b.docs), cache, source, wall, os.Getenv("DESKTOP_PREVIEW_PUBLISH_KEY"), os.Getenv("BETA_PROMOTION_TOKEN")), nil
}
