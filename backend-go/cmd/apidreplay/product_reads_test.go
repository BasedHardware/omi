package apidreplay

import (
	"context"
	"crypto/rand"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestProductReadsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "goal-reads"), goalReadsUnit)
	replay(t, unpackCases(t, "screen-summary"), func(_ *testing.T, e env) apix.Unit {
		s := screenframestore.Store{Docs: e.Docs, Clock: e.Clock, Codec: crypt.New(corpusKey)}
		return screenframes.Unit(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text})
	})
	replay(t, unpackCases(t, "shared-reads"), func(_ *testing.T, e env) apix.Unit {
		views := conversationviews.New(e.Docs, crypt.New(corpusKey)).WithMedia(e.Redis, nil)
		return conversations.Unit(views, e.Clock)
	})
	replay(t, unpackCases(t, "folder-reads"), folderUnit)
	replay(t, unpackCases(t, "folder-reads-enhanced"), folderUnit)
	replay(t, unpackCases(t, "item-reads"), itemUnit)
}

func folderUnit(_ *testing.T, e env) apix.Unit {
	s := folderstore.New(e.Docs, func() (string, error) { return mutationID(e), nil })
	views := conversationviews.New(e.Docs, crypt.New(corpusKey)).WithList(conversationviews.ListConfig{FreeHistory: func(context.Context, apix.Call) (string, bool) {
		v, ok := e.Variables["TEST_HISTORY_RULE"]
		return v, ok
	}, MaxDocuments: 25000, ReadBudget: 24 * time.Second}, e.Clock, nil)
	return folders.Unit(folders.Ports{Folders: s, Membership: s, Views: views, Clock: e.Clock})
}

func itemUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	s := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
	// These fixtures need no external search, shares, list throttle or task links.
	type searchPort = actionitems.Search
	var unused struct {
		searchPort
		actionitems.Directory
		actionitems.Throttle
		actionitems.Links
	}
	u, err := actionitems.Unit(actionitems.Ports{Reader: s, Conversations: s, Writer: s, Cache: s, Shares: s, Search: unused, Directory: unused, Throttle: unused, Links: unused}, actionitems.Config{Clock: e.Clock, ShareBaseURL: actionitems.DefaultShareBaseURL, ListBudget: actionitems.DefaultListBudget, ListMaxDocuments: actionitems.DefaultListMaxDocuments})
	if err != nil {
		t.Fatal(err)
	}
	return u
}

const corpusKey = "test-encryption-secret-for-e2e-testing-32chars!"

func checkProductContent(t *testing.T, id, body string) {
	t.Helper()
	switch id {
	case "item-reads-product-source-marked", "item-reads-product-source-merged", "folder-reads-product-history":
		for _, text := range []string{"Walk", "Synthetic overview.", "Synthetic c"} {
			if strings.Contains(body, text) {
				t.Error("response contains fixture content")
			}
		}
	}
}

func goalReadsUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	s := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
	u, err := goals.Unit(goalstore.New(e.Docs, e.Clock, func() string { return mutationID(e) }, s.Invalidator()))
	if err != nil {
		t.Fatal(err)
	}
	return u
}
