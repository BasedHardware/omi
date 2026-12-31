package main

import (
	"cmp"
	"context"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

func (b *batch) developerKeys() (apix.Unit, error) {
	return developer.Inventory(devapistore.New(b.docs, clock.System{}, 0).ListAdmittedKeys, mcpscopes.ReadOnlyScopes(), developer.Fences{
		Cutover: developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), Directory: developerFence("DIRECTORY_ROUTING_MODE"),
	}), nil
}

type developerAuth struct{ verifier *devapistore.Authenticator }

func (a developerAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	bounded, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	return a.verifier.Authenticate(bounded, class, in)
}

func (b *batch) configureDeveloperAuth(auth apix.Authenticators) error {
	stamp := func(ctx context.Context, owner, id string, at time.Time) error {
		err := b.docs.TouchDeveloperCredential(ctx, owner, id, at)
		writeacct.Record(ctx, writeacct.DeveloperCredential, writeacct.Result(err))
		return err
	}
	verifier, err := devapistore.NewAuthenticator(b.docs, devapistore.NewCache(b.redis), clock.System{}, stamp)
	if err != nil {
		return err
	}
	auth[apix.AuthDevAPIKey] = developerAuth{verifier}
	return nil
}

// Forward routing also checks these preconditions on every serving Python
// revision. Never silently ignore an enabled multi-plane or daily-cap policy.
func developerBlocked(name string) bool {
	value, configured := os.LookupEnv(name)
	if name == "ACCOUNT_CUTOVER_ENFORCEMENT" {
		switch strings.ToLower(strings.TrimSpace(value)) {
		case "off", "false", "no", "0":
			configured = false
		}
	}
	if name == "DIRECTORY_ROUTING_MODE" && value == "off" {
		configured = false
	}
	return configured
}

func developerFence(name string) developer.Fence {
	configured := developerBlocked(name)
	return func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) {
		if configured {
			return nil, &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Developer API temporarily unavailable"}
		}
		return nil, nil
	}
}

func (b *batch) developerCards() (apix.Unit, error) {
	if b.docs == nil {
		return developer.Cards(nil, nil, developer.Fences{}), nil
	}
	fences := developer.Fences{Cutover: developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), Directory: developerFence("DIRECTORY_ROUTING_MODE"), DailyCap: developerFence("LADDER_V1_MCP_DAILY_CAPS_ENABLED")}
	read := devapistore.New(b.docs, clock.System{}, 0).Cards(b.listConfig().DeveloperCard, folderstore.NamesInSnapshot, clock.System{}.Now)
	take := func(ctx context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
		return b.Take(ctx, limit, key)
	}
	return developer.Cards(read, take, fences), nil
}

func (b *batch) developerAdmission() (developer.RateBucket, developer.Fences) {
	fences := developer.Fences{Cutover: developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), Directory: developerFence("DIRECTORY_ROUTING_MODE"), DailyCap: developerFence("LADDER_V1_MCP_DAILY_CAPS_ENABLED")}
	take := func(ctx context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
		return b.Take(ctx, limit, key)
	}
	return take, fences
}

func (b *batch) developerReads() (apix.Unit, error) {
	take, fences := b.developerAdmission()
	return developer.Reads(devapistore.New(b.docs, clock.System{}, 0), take, fences), nil
}

func (b *batch) developerGoals() (apix.Unit, error) {
	take, fences := b.developerAdmission()
	return developer.Goals(goalstore.New(b.docs, clock.System{}, uuid.NewString, b.itemStore().Invalidator()), take, fences), nil
}

func (b *batch) developerKeyWrites() (apix.Unit, error) {
	store := &devtailstore.Store{Docs: b.docs, Redis: b.redis, Clock: clock.System{}}
	u := devtail.KeyWrites(store, mcpscopes.DefaultScopes(), mcpscopes.SupportedScopes(), mcpscopes.ReadOnlyScopes(), mcpCapture())
	if b.docs != nil && (developerBlocked("ACCOUNT_CUTOVER_ENFORCEMENT") || developerBlocked("DIRECTORY_ROUTING_MODE")) {
		for i := range u.Routes {
			u.Routes[i].Handle = func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				return apix.Output{}, devtail.Refuse(503, "Developer API temporarily unavailable")
			}
		}
	}
	return u, nil
}

func mcpCapture() func(context.Context, apix.Call, string) {
	return mcpkeys.CaptureCreated(cmp.Or(os.Getenv("POSTHOG_HOST"), "https://us.i.posthog.com"), os.Getenv("POSTHOG_EVENTS_API_KEY"), cmp.Or(os.Getenv("OMI_ENV_STAGE"), os.Getenv("ENVIRONMENT"), "unknown"), os.Getenv("POSTHOG_INTERNAL_UIDS"), os.Getenv("POSTHOG_TEST_UIDS"))
}
