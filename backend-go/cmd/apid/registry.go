package main

import (
	"context"
	"errors"
	"log/slog"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/desktopstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// Cache approvals are scoped to a single unit and exact GET pattern.
func registeredUnits() registry {
	catalog := appscatalog.Unit(appscatalog.Ports{})
	catalog.Name = "appscatalog"
	return registry{
		readUnit(edge.Unit(edge.Ports{}), (*batch).edge, "/v1/static-map", "/v1/flags"),
		readUnit(updates.Declaration(), (*batch).updates,
			"/v2/firmware/latest", "/v2/firmware/stable", "/v2/firmware/version",
			"/v2/desktop/appcast.xml", "/v2/desktop/download/latest", "/v2/desktop/download/beta",
			"/v2/desktop/update-feed/windows", "/v2/desktop/download/windows"),
		readUnit(catalog, (*batch).catalog,
			"/v1/apps", "/v2/apps", "/v2/apps/capability/{capability_id}/grouped", "/v2/apps/search",
			"/v1/approved-apps", "/v1/apps/popular", "/v1/apps/{app_id}"),
		readUnit(desktop.Declaration(), (*batch).desktop),
	}
}

func readUnit(u apix.Unit, build func(*batch) (apix.Unit, error), cached ...string) UnitDescriptor {
	d := UnitDescriptor{Declaration: u, Mode: ModeReadOnly, CacheReads: make(map[RouteKey]bool)}
	for _, path := range cached {
		d.CacheReads[RouteKey{"GET", path}] = true
	}
	d.Build = func(b *batch) (map[RouteKey]Binding, error) {
		unit, err := build(b)
		if err != nil {
			return nil, err
		}
		if len(unit.Routes) != len(u.Routes) {
			return nil, errors.New("constructor route count changed")
		}
		bindings := make(map[RouteKey]Binding, len(unit.Routes))
		for i, r := range unit.Routes {
			declared := u.Routes[i]
			if r.Method != declared.Method || r.Pattern != declared.Pattern || r.Policy.Effect != declared.Policy.Effect {
				return nil, errors.New("constructor route or effect changed")
			}
			key := RouteKey{r.Method, r.Pattern}
			if _, exists := bindings[key]; exists {
				return nil, errors.New("duplicate binding")
			}
			bindings[key] = Binding{Handle: r.Handle, Verify: r.Verify}
		}
		return bindings, nil
	}
	return d
}

func (b *batch) edge() (apix.Unit, error) {
	maps, err := edgestore.NewMaps(edgestore.MapsConfig{Origin: edgestore.MapsOrigin, Key: os.Getenv("GOOGLE_MAPS_API_KEY")})
	if err != nil {
		return apix.Unit{}, err
	}
	return edge.Unit(edge.Ports{
		Flags: b.flags, Trends: edgestore.NewTrends(b.docs, b.docs), MapCache: edgestore.NewMapCache(b.redis, slog.Default()),
		Maps: maps, Metrics: edgestore.NewMetrics(b.metrics), Clock: clock.System{},
		Config: edge.Config{MetricsSecret: os.Getenv("METRICS_SECRET"), HoldIOSMinBuild: os.Getenv("MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD"), FlagsMaxAge: edge.DefaultFlagsMaxAge},
	}), nil
}

func (b *batch) catalog() (apix.Unit, error) {
	cfg, err := appscatalog.ConfigFrom(appscatalog.Env{
		Reviewers: os.Getenv("MARKETPLACE_APP_REVIEWERS"), ThumbnailBucket: os.Getenv("BUCKET_APP_THUMBNAILS"),
		AndroidBilling: os.Getenv("ANDROID_BILLING"), PlayMinBuild: os.Getenv("ANDROID_PLAY_BILLING_MIN_BUILD"),
		PlayAccountKey: os.Getenv("PLAY_ACCOUNT_ID_HMAC_KEY"), PluginTransport: os.Getenv("OMI_PLUGIN_TRANSPORT_JSON"),
	})
	if err != nil {
		return apix.Unit{}, err
	}
	store := appsstore.New(b.docs, b.redis, clock.System{})
	return appscatalog.Unit(appscatalog.Ports{Catalog: store, Viewer: store, Signals: store, Creators: store, Config: cfg}), nil
}

func optionalEnv(name string) *string {
	v, ok := os.LookupEnv(name)
	if !ok {
		return nil
	}
	return &v
}

func (b *batch) desktop() (apix.Unit, error) {
	probe, err := desktopstore.NewRedisReadiness(b.redis)
	if err != nil {
		return apix.Unit{}, err
	}
	return desktop.New(desktop.Config{
		ReleaseTag: optionalEnv("RELEASE_TAG"), ReleaseSHA: optionalEnv("RELEASE_SHA"), ReleaseChannel: optionalEnv("RELEASE_CHANNEL"),
		BackendReleaseSHA: optionalEnv("BACKEND_RELEASE_SHA"), BackendReleaseChannel: optionalEnv("BACKEND_RELEASE_CHANNEL"),
	}, probe, func(key string) bool { _, ok := os.LookupEnv(key); return ok })
}

func (b *batch) updates() (apix.Unit, error) {
	c := clock.System{}
	github, err := githubreleases.New(b.githubConfig, safehttp.NewBreakers(c), c)
	if err != nil {
		return apix.Unit{}, err
	}
	b.github = github
	lists, err := updatesstore.NewReleaseLists(b.redis, github, c, b.namespace, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	cache, err := updatesstore.NewPointerCache(b.redis, c, b.namespace, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	docs := updatesstore.NewDocuments(b.docs)
	pointers, err := updatesstore.NewPointers(cache, docs)
	if err != nil {
		return apix.Unit{}, err
	}
	mode := updates.PointersPrimary
	if os.Getenv("DESKTOP_UPDATE_POINTERS_MODE") == "legacy" {
		mode = updates.PointersLegacy
	}
	return updates.Unit(updates.Ports{Registry: docs, Releases: lists, Pointers: pointers, Previews: docs, Policies: docs, Notices: notices{b.flags}, Clock: c, Mode: mode})
}

type notices struct{ flags *edgestore.Flags }

func (n notices) Current(ctx context.Context, call apix.Call) *rules.Notice {
	for _, r := range n.flags.Snapshot(ctx, call).Rules {
		if r.Key == "maintenance_notice" && r.Active && r.Rollout >= 100 && len(r.DenyUIDs) == 0 && len(r.Platforms) == 0 {
			if notice, ok := rules.ParseNotice(r.Payload); ok {
				return &notice
			}
		}
	}
	return nil
}
