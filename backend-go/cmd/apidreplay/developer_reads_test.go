package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeveloperReads(t *testing.T) {
	auth := make(apix.Authenticators)
	replay(t, "testdata/developer-read", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		verify, err := devapistore.NewAuthenticator(e.Docs, devapistore.NewCache(e.Redis), e.Clock, e.Docs.TouchDeveloperCredential)
		if err != nil {
			t.Fatal(err)
		}
		auth[apix.AuthDevAPIKey] = verify
		allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
		s := devapistore.New(e.Docs, e.Clock, 0)
		return developer.Metadata(developer.Ports{Keys: s, Content: s, Folders: developerFolders{folderstore.New(e.Docs, nil)},
			Fences: developer.Fences{Cutover: allow, Directory: allow, DailyCap: allow},
			Limits: func(ctx context.Context, _ apix.Call, l apix.RateLimit, key string) (apix.Count, error) {
				return redisLimiter{e.Redis}.Take(ctx, l, key)
			}})
	}, func(d *apitest.Deps) { d.Auth = auth })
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
