package main

import (
	"context"
	"errors"
	"net/http"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

func (b *batch) developerWrite() (apix.Unit, error) {
	cutover, directory := developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), developerFence("DIRECTORY_ROUTING_MODE")
	store := &devtailstore.Store{Docs: b.docs, Redis: b.redis, Clock: clock.System{}, MCPApp: mcpkeys.GrantApp, Generate: devtailstore.Generate}
	u := devtail.Unit(store, func(ctx context.Context, c apix.Call, in apix.Input) *apix.Error {
		if _, bad := cutover(ctx, c, in); bad != nil {
			return bad
		}
		_, bad := directory(ctx, c, in)
		return bad
	})
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool { return r.Method == http.MethodPost })
	return u, nil
}

func (b *batch) developerKeys() (apix.Unit, error) {
	return developer.Inventory(devapistore.New(b.docs, clock.System{}, 0), developer.Fences{
		Cutover: developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), Directory: developerFence("DIRECTORY_ROUTING_MODE"),
	}), nil
}

func (f firebaseVerifier) inventory(ctx context.Context, in apix.Input) (apix.Principal, *apix.Error) {
	verify := devapistore.FirebaseBearer(func(ctx context.Context, token string) (string, error) {
		uid, err := f.v.Verify(ctx, token)
		if errors.Is(err, firebaseauth.ErrKeysUnavailable) {
			return "", devapistore.ErrFirebaseUnavailable
		}
		return uid, err
	})
	return verify.Authenticate(ctx, apix.AuthFirebaseUser, in)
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
func developerFence(name string) developer.Fence {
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
	read := devapistore.New(b.docs, clock.System{}, 0).Cards(conversationviews.DeveloperCard, folderstore.NamesInSnapshot, prepareDeveloperRows(os.Getenv("ENCRYPTION_SECRET")))
	take := func(ctx context.Context, _ apix.Call, limit apix.RateLimit, key string) (apix.Count, error) {
		return b.Take(ctx, limit, key)
	}
	return developer.Cards(read, take, fences), nil
}
