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

func (b *batch) desktopPublishers() (apix.Unit, error) {
	if b.docs == nil {
		return updates.WithOperators(context.Background(), updates.DesktopPublishers(nil, nil, nil, clock.System{}, "", ""), nil, nil, nil, clock.System{}, nil), nil
	}
	wall := clock.System{}
	cache, err := updatesstore.NewPointerCache(b.redis, wall, b.namespace, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	source := githubreleases.NewCandidates(os.Getenv("GITHUB_TOKEN"), optionalEnv("BETA_CANDIDATE_MAX_AGE_SECONDS"), nil)
	var admin *apix.AdminKey
	if key := os.Getenv("ADMIN_KEY"); key != "" {
		admin, err = apix.NewAdminKey(key, false)
		if err != nil {
			return apix.Unit{}, err
		}
	}
	docs := updatesstore.NewDocuments(b.docs)
	unit := updates.DesktopPublishers(docs, cache, source, wall, os.Getenv("DESKTOP_PREVIEW_PUBLISH_KEY"), os.Getenv("BETA_PROMOTION_TOKEN"))
	return updates.WithOperators(context.Background(), unit, docs, updatesstore.NewPublisher(b.docs, cache), source, wall, admin), nil
}
