package apidreplay

import (
	"context"
	"encoding/hex"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeveloperReads(t *testing.T) {
	replayDeveloper(t, "developer-read")
}

func TestDeveloperGoals(t *testing.T) { replayDeveloper(t, "developer-goals") }

func replayDeveloper(t *testing.T, name string) {
	t.Helper()
	auth := make(apix.Authenticators)
	replay(t, "testdata/"+name, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		verify, err := devapistore.NewAuthenticator(e.Docs, devapistore.NewCache(e.Redis), e.Clock, e.Docs.TouchDeveloperCredential)
		if err != nil {
			t.Fatal(err)
		}
		auth[apix.AuthDevAPIKey] = verify
		allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
		fences := developer.Fences{Cutover: allow, Directory: allow, DailyCap: allow}
		limits := func(ctx context.Context, _ apix.Call, l apix.RateLimit, key string) (apix.Count, error) {
			return redisLimiter{e.Redis}.Take(ctx, l, key)
		}
		if name == "developer-goals" {
			g := goalstore.New(e.Docs, e.Clock, developerUUID, nil)
			return developer.Goals(devapistore.GoalStore{Store: g, Begin: actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{}).Invalidator().Begin}, limits, fences)
		}
		s := devapistore.New(e.Docs, e.Clock, 0)
		return developer.Metadata(developer.Ports{
			Keys: s, Content: s,
			ActionItems: s,
			Folders:     developerFolders{folderstore.New(e.Docs, func() (string, error) { return uuid.NewString(), nil })},
			Fences:      fences, Limits: limits})
	}, func(d *apitest.Deps) {
		d.Auth = auth
		d.Fences = []apix.Fence{developer.MetadataFence{Limits: d.Limiter}}
	})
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

// Goal updates rotate the writer ticket with a new random 16-byte value.
func maskGoalVersion(t *testing.T, state any, uid string) {
	t.Helper()
	keys, ok := state.(map[string]any)
	if !ok {
		return
	}
	entry, ok := keys[actionitemstore.TicketKey(uid)].(map[string]any)
	if !ok {
		return
	}
	value, ok := entry["value"].(string)
	if !ok {
		t.Fatal("missing task version")
	}
	if raw, err := hex.DecodeString(value); err != nil || len(raw) != 16 {
		t.Fatal("invalid task version")
	}
	entry["value"] = "<version>"
}
