package main

import (
	"context"
	"crypto/rand"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/accountreadsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/desktopstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/transcribehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// Rate limits that allow outages can use Redis when configured without
// making it a startup or readiness dependency.
func requiresRedis(name string) bool {
	switch name {
	// One unit per line, so units added on separate branches touch separate lines.
	case "account-reads",
		"app-oauth",
		"app-personas",
		"app-thumbnails",
		"chat-sessions",
		"conversations",
		"desktop-prompts",
		"developer-keys",
		"device-diagnostics-read",
		"entitlements",
		"entity-pages",
		"folders",
		"insights",
		"integration-writes",
		"integrations",
		"mcp-metadata",
		"memories",
		"review",
		"screen-frames",
		"searchtools",
		"speech-stt-availability",
		"support-cli",
		"task-asana",
		"task-attribution",
		"task-clickup",
		"task-integrations-reads",
		"task-presence",
		"task-settings",
		"usage-quota",
		userstail.MigrationName,
		"userstail",
		"voice-inbox",
		"voice-proxy",
		"workstream-detail",
		"workstreams":
		return false
	default:
		return true
	}
}

func readUnit(u apix.Unit, build func(*batch) (apix.Unit, error), cached ...string) UnitDescriptor {
	d := UnitDescriptor{needsDocs: u.Name != "desktop" && u.Name != "mcp-metadata", needsRedis: requiresRedis(u.Name), Declaration: u, Mode: ModeReadOnly, CacheReads: make(map[RouteKey]bool)}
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
			if r.Method != declared.Method || r.Pattern != declared.Pattern || r.Policy.Effect != declared.Policy.Effect || r.Policy.AuthActivity != declared.Policy.AuthActivity {
				return nil, errors.New("constructor route or effect changed")
			}
			key := RouteKey{r.Method, r.Pattern}
			if _, exists := bindings[key]; exists {
				return nil, errors.New("duplicate binding")
			}
			bindings[key] = Binding{Handle: r.Handle, Verify: r.Verify, Refused: r.Refused}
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

// The MCP discovery documents must name Python's issuer and resource: pin both env values to
// Python's before the unit takes traffic.
func (b *batch) mcpMetadata() (apix.Unit, error) {
	return mcpoauth.MetadataUnit(mcpoauth.MetadataConfig{Issuer: os.Getenv("MCP_AUTHORIZATION_SERVER_URL"), Resource: os.Getenv("MCP_RESOURCE_URL")})
}

func (b *batch) desktopPrompts() (apix.Unit, error) {
	if b.docs == nil {
		return adminopstail.PromptsDeclaration(), nil
	}
	prompts, err := adminopstailstore.NewPrompts(b.docs, clock.System{})
	if err != nil {
		return apix.Unit{}, err
	}
	return adminopstail.PromptsUnit(adminopstail.PromptsPorts{Prompts: prompts})
}

func (b *batch) accountReads() (apix.Unit, error) {
	s := accountreadsstore.New(b.docs)
	return userstail.AccountReadsUnit(userstail.AccountReadsPorts{Control: s, Deletion: s, GraceDays: deletionGraceDays()})
}

func (b *batch) sttAvailability() (apix.Unit, error) { return transcribehttp.AvailabilityUnit() }

func (b *batch) taskAsana() (apix.Unit, error) {
	return taskintegrations.AsanaUnit(b.taskProviders()), nil
}

func (b *batch) taskProviders() taskintegrationsstore.Providers {
	return taskintegrationsstore.Providers{Store: taskintegrationsstore.New(b.docs, nil, nil, nil), Client: taskHTTPClient(), Clock: clock.System{},
		ClientID: os.Getenv("ASANA_CLIENT_ID"), ClientSecret: os.Getenv("ASANA_CLIENT_SECRET"),
		GoogleID: os.Getenv("GOOGLE_TASKS_CLIENT_ID"), GoogleSecret: os.Getenv("GOOGLE_TASKS_CLIENT_SECRET")}
}

func taskHTTPClient() *http.Client {
	return &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
}

func (b *batch) taskAttribution() (apix.Unit, error) {
	return taskintegrations.AttributionUnit(taskintegrationsstore.New(b.docs, taskintegrationsstore.Subjects{}, nil, nil), clock.System{}), nil
}

func (b *batch) taskCallback() (apix.Unit, error) {
	return taskintegrations.CallbackUnit(oauth.Callbacks{
		Docs: b.docs, Client: taskHTTPClient(), Clock: clock.System{},
		ClientID: os.Getenv("ASANA_CLIENT_ID"), ClientSecret: os.Getenv("ASANA_CLIENT_SECRET"),
		GoogleID: os.Getenv("GOOGLE_TASKS_CLIENT_ID"), GoogleSecret: os.Getenv("GOOGLE_TASKS_CLIENT_SECRET"),
		Redis: b.redis, BaseURL: os.Getenv("BASE_API_URL"),
		TodoistID: os.Getenv("TODOIST_CLIENT_ID"), TodoistSecret: os.Getenv("TODOIST_CLIENT_SECRET"),
		ClickUpID: os.Getenv("CLICKUP_CLIENT_ID"), ClickUpSecret: os.Getenv("CLICKUP_CLIENT_SECRET"),
	}), nil
}

func (b *batch) taskClickUp() (apix.Unit, error) {
	if b.mode != 0 && b.clickUp == nil {
		client, err := httpx.New("https://api.clickup.com", 0, 10*time.Second, clock.System{})
		if err != nil {
			return apix.Unit{}, err
		}
		b.clickUp = client
	}
	return taskintegrations.ClickUpUnit(taskintegrationsstore.ClickUp{Store: taskintegrationsstore.New(b.docs, nil, nil, nil), Client: b.clickUp}), nil
}

func (b *batch) taskContext() (apix.Unit, error) {
	promoter, err := b.promoter()
	if err != nil {
		return apix.Unit{}, err
	}
	return taskintegrations.ContextUnit(taskintegrationsstore.New(b.docs, taskintegrationsstore.Subjects{}, promoter, nil), clock.System{}), nil
}

func (b *batch) taskIntegrationReads() (apix.Unit, error) {
	return taskintegrations.ReadsUnit(taskintegrationsstore.New(b.docs, nil, nil, nil))
}

func (b *batch) taskOAuth() (apix.Unit, error) {
	return taskintegrations.OAuthUnit(taskintegrationsstore.OAuthStates{Redis: b.redis}, clock.System{}, os.Getenv), nil
}

func (b *batch) taskProvider() (apix.Unit, error) {
	return taskintegrations.ProviderUnit(b.taskProviders()), nil
}

func (b *batch) taskSettings() (apix.Unit, error) {
	return taskintegrations.SettingsUnit(taskintegrationsstore.New(b.docs, nil, nil, nil), clock.System{}), nil
}

// usageQuota refuses a request carrying a BYOK key header (503): the URL map's header
// guard keeps those on Python. The refusal counter is registered at startup, so it reads 0
// until one reaches apid.
func (b *batch) usageQuota() (apix.Unit, error) {
	if b.metrics == nil {
		return apix.Unit{}, errors.New("usage-quota requires the metrics registry")
	}
	refused := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_usage_quota_byok_refusals_total",
		Help: "Usage-quota requests apid refused (503) because they carried an X-BYOK key header the URL map should have kept on Python."})
	if err := b.metrics.Register(refused); err != nil {
		return apix.Unit{}, err
	}
	return userstail.UsageQuotaUnit(usagequotastore.New(b.docs, clock.System{}), refused.Inc)
}

func (b *batch) catalogStore() *appsstore.Store {
	if b.appCatalog == nil {
		b.appCatalog = appsstore.New(b.docs, b.redis, clock.System{})
	}
	return b.appCatalog
}

func (b *batch) appRemoval() (apix.Unit, error) {
	return appscatalog.RemovalUnit(b.catalogStore()), nil
}

func (b *batch) appPending() (apix.Unit, error) {
	return appscatalog.PendingUnit(b.catalogStore()), nil
}
func (b *batch) appSummary() (apix.Unit, error) {
	return appscatalog.SummaryUnit(b.catalogStore()), nil
}

func (b *batch) appInstalls() (apix.Unit, error) {
	cfg, err := appscatalog.ConfigFrom(appscatalog.Env{Reviewers: os.Getenv("MARKETPLACE_APP_REVIEWERS"), PluginTransport: os.Getenv("OMI_PLUGIN_TRANSPORT_JSON")})
	if err != nil {
		return apix.Unit{}, err
	}
	events, err := appsstore.InstallEvents(b.metrics)
	if err != nil {
		return apix.Unit{}, err
	}
	return appscatalog.InstallUnit(appsstore.New(b.docs, b.redis, clock.System{}), cfg, appsstore.SetupTransport(appsstore.PublicTransport()), events), nil
}

func (b *batch) appReauthorize() (apix.Unit, error) {
	return appscatalog.ReauthorizeUnit(appsstore.New(b.docs, b.redis, clock.System{}), appsstore.MetadataClient{Transport: appsstore.PublicTransport()}, rand.Read), nil
}

func (b *batch) appKeys() (apix.Unit, error) {
	return appscatalog.KeyUnit(appsstore.New(b.docs, b.redis, clock.System{}), clock.System{}, rand.Read), nil
}

func (b *batch) appOAuth() (apix.Unit, error) {
	store := appsstore.New(b.docs, nil, clock.System{})
	env := func(k string) string {
		if v, ok := os.LookupEnv(k); ok {
			return v
		}
		return "None"
	}
	return appscatalog.AuthorizeUnit(store, store, appscatalog.FirebaseWeb{APIKey: env("FIREBASE_API_KEY"), Domain: env("FIREBASE_AUTH_DOMAIN"), Project: env("FIREBASE_PROJECT_ID")}), nil
}

func (b *batch) appPersonas() (apix.Unit, error) {
	return appscatalog.PersonaUnit(appsstore.New(b.docs, nil, clock.System{})), nil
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
	store := b.catalogStore()
	if b.redis != nil {
		b.loops = append(b.loops, store.WatchInvalidations)
	}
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
		ReleaseTag:            optionalEnv("OMI_DESKTOP_RELEASE_TAG"),
		ReleaseSHA:            optionalEnv("OMI_DESKTOP_RELEASE_SHA"),
		ReleaseChannel:        optionalEnv("OMI_DESKTOP_RELEASE_CHANNEL"),
		BackendReleaseSHA:     optionalEnv("OMI_DESKTOP_BACKEND_RELEASE_SHA"),
		BackendReleaseChannel: optionalEnv("OMI_DESKTOP_BACKEND_RELEASE_CHANNEL"),
		FallbackBackendSHA:    os.Getenv("OMI_BACKEND_RELEASE_SHA"),
	}, probe, func(key string) bool { _, ok := os.LookupEnv(key); return ok })
}

func (b *batch) updates() (apix.Unit, error) {
	c := clock.System{}
	b.githubConfig.Token = os.Getenv("GITHUB_TOKEN")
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
	if strings.EqualFold(os.Getenv("DESKTOP_UPDATE_POINTERS_MODE"), "legacy") {
		mode = updates.PointersLegacy
	}
	bridgeBuild, bridgeTag := os.Getenv("OMI_DESKTOP_SPARKLE_BRIDGE_BUILD"), os.Getenv("OMI_DESKTOP_SPARKLE_BRIDGE_TAG")
	bridge, ok := rules.ParseSparkleBridge(bridgeBuild, bridgeTag)
	if !ok {
		slog.Warn("desktop_sparkle_bridge_misconfigured", slog.String("build", bridgeBuild), slog.String("tag", bridgeTag))
	}
	missed := func(tag string) {
		slog.Warn("desktop_sparkle_bridge_missed", slog.String("tag", tag))
	}
	return updates.Unit(updates.Ports{
		Registry: docs, Releases: lists, Pointers: pointers, Previews: docs, Policies: docs, Notices: notices{b.flags}, Clock: c,
		Mode: mode, Bridge: bridge, BridgeMissed: missed,
	})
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
