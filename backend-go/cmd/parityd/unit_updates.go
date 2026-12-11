package main

import (
	"context"
	"errors"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

func mountUpdates(k *Kit) (Mount, error) {
	base := k.Providers["github.releases"]
	if base == "" {
		return Mount{}, errors.New("updates parity requires the github.releases provider stub")
	}
	github, err := githubreleases.New(githubreleases.Config{Base: base, Token: apitest.TestAdminKey}, safehttp.NewBreakers(k.Clock), k.Clock)
	if err != nil {
		return Mount{}, err
	}
	releases, err := updatesstore.NewReleaseLists(k.Redis, github, k.Clock, "", nil)
	if err != nil {
		return Mount{}, err
	}
	cache, err := updatesstore.NewPointerCache(k.Redis, k.Clock, "", nil)
	if err != nil {
		return Mount{}, err
	}
	docs := updatesstore.NewDocuments(k.Docs)
	pointers, err := updatesstore.NewPointers(cache, docs)
	if err != nil {
		return Mount{}, err
	}

	registry, err := updatesstore.NewRegistry(docs, pointers, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	evidence, err := githubreleases.NewEvidence(github, base, k.Clock, 7*24*time.Hour)
	if err != nil {
		return Mount{}, err
	}
	unit, err := updates.Unit(updates.Ports{
		Registry: registry, Beta: registry, Evidence: evidence,
		PreviewKey:       "apitest-preview-publish-key-0123456789abcdef",
		BetaPromotionKey: "apitest-beta-promotion-token-0123456789abcdef",
		Releases:         releases, Pointers: pointers, Previews: docs, Policies: docs,
		Notices: updatesNoNotice{}, Clock: k.Clock, Mode: updates.PointersPrimary,
	})
	if err != nil {
		return Mount{}, err
	}
	mount := k.Serve(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	handler := mount.Handler
	mount.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer github.Close()
		defer evidence.Close()
		handler.ServeHTTP(w, r)
	})
	return mount, nil
}

type updatesNoNotice struct{}

func (updatesNoNotice) Current(context.Context, apix.Call) *rules.Notice { return nil }
