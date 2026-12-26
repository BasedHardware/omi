package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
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

func (b *batch) configureDeveloperAuth(auth apix.Authenticators, names []string) error {
	if !slices.Contains(names, "developer-cards") && !slices.Contains(names, "developer-goals") && !slices.Contains(names, "developer-read") {
		return nil
	}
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
func developerPolicy(name string) *apix.Error {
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
	if configured {
		return &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Developer API temporarily unavailable"}
	}
	return nil
}

func developerFence(name string) developer.Fence {
	bad := developerPolicy(name)
	return func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, bad }
}

func (b *batch) developerCards() (apix.Unit, error) {
	if b.docs == nil {
		return developer.Cards(nil, nil, nil, developer.Fences{}), nil
	}
	fences := developerFences()
	s := devapistore.New(b.docs, clock.System{}, 0)
	full := prepareDeveloperRows(os.Getenv("ENCRYPTION_SECRET"))
	read := s.Cards(conversationviews.DeveloperCard, folderstore.NamesInSnapshot, full)

	return developer.Cards(read, s.Detail(folderstore.NamesInSnapshot, full), b.developerLimit, fences), nil
}

func (b *batch) developerRead() (apix.Unit, error) {
	s := devapistore.New(b.docs, clock.System{}, 0)
	return developer.Metadata(developer.Ports{
		Keys: s, Content: s,
		ActionItems: s,
		Folders:     developerFolders{folderstore.New(b.docs, func() (string, error) { return uuid.NewString(), nil })},
		Fences:      developerFences(),
		Limits:      b.developerLimit,
		Audit:       developerAudit{slog.Default()}}), nil
}

type developerFolders struct{ *folderstore.Store }

func (f developerFolders) Folders(ctx context.Context, c apix.Call) ([]developer.Document, error) {
	list, err := f.List(ctx, c)
	if err != nil {
		return nil, err
	}
	out := make([]developer.Document, 0, len(list.Folders))
	for _, v := range list.Folders {
		out = append(out, developer.Document{"id": v.ID, "name": v.Name, "description": v.Description, "icon": v.Icon, "color": v.Color,
			"created_at": rules.WireTime(v.CreatedAt), "updated_at": rules.WireTime(v.UpdatedAt), "order": v.Order, "is_system": v.IsSystem,
			"is_default": v.IsDefault, "conversation_count": v.ConversationCount})
	}
	return out, nil
}

func developerFences() developer.Fences {
	return developer.Fences{Cutover: developerFence("ACCOUNT_CUTOVER_ENFORCEMENT"), Directory: developerFence("DIRECTORY_ROUTING_MODE"), DailyCap: developerFence("LADDER_V1_MCP_DAILY_CAPS_ENABLED")}
}

func (b *batch) developerLimit(ctx context.Context, _ apix.Call, l apix.RateLimit, key string) (apix.Count, error) {
	return b.Take(ctx, l, key)
}

func (b *batch) developerGoals() (apix.Unit, error) {
	g := goalstore.New(b.docs, clock.System{}, uuid.NewString, nil)
	return developer.Goals(devapistore.GoalStore{Store: g, Begin: b.itemStore().Invalidator().Begin}, b.developerLimit, developerFences()), nil
}

func (b *batch) configureMetadataFence(cfg *apix.Config, names []string) {
	if !slices.Contains(names, "developer-read") {
		return
	}
	audit := developerAudit{slog.Default()}
	f := developer.MetadataFence{Limits: b}
	cfg.LimitRefused = audit.shellLimit
	for _, name := range []string{"ACCOUNT_CUTOVER_ENFORCEMENT", "DIRECTORY_ROUTING_MODE", "LADDER_V1_MCP_DAILY_CAPS_ENABLED"} {
		if f.Refuse = developerPolicy(name); f.Refuse != nil {
			break
		}
	}
	cfg.Fences = append(cfg.Fences, auditedFence{f, audit})
}
