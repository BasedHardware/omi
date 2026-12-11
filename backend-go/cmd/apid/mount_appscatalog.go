package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// mountAppsCatalog mounts the apps catalog's fifteen read routes. The keys are the ones the
// Python routes read, with Python's meaning; appscatalog.ConfigFrom says which values this
// unit refuses to mount under.
func mountAppsCatalog(b *builder) (apix.Unit, error) {
	reviewers, _ := b.Env("MARKETPLACE_APP_REVIEWERS")
	bucket, _ := b.Env("BUCKET_APP_THUMBNAILS")
	billing, _ := b.Env("ANDROID_BILLING")
	minBuild, _ := b.Env("ANDROID_PLAY_BILLING_MIN_BUILD")
	accountKey, _ := b.Env("PLAY_ACCOUNT_ID_HMAC_KEY")
	transport, _ := b.Env("OMI_PLUGIN_TRANSPORT_JSON")

	cfg, err := appscatalog.ConfigFrom(appscatalog.Env{
		Reviewers: reviewers, ThumbnailBucket: bucket, AndroidBilling: billing,
		PlayMinBuild: minBuild, PlayAccountKey: accountKey, PluginTransport: transport,
	})
	if err != nil {
		return apix.Unit{}, err
	}
	store := appsstore.New(b.Docs, b.Redis, b.Clock)
	return appscatalog.Unit(appscatalog.Ports{Catalog: store, Viewer: store, Signals: store, Creators: store, Config: cfg}), nil
}
