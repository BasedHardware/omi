package main

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type writeFixturePorts struct{}

func (writeFixturePorts) Heal(context.Context, apix.Call, string) conversationwrites.HealResult {
	return conversationwrites.NotEligible
}

func (writeFixturePorts) Plan(context.Context, *docstore.Tx, string) (conversationwritestore.DirtyPlan, error) {
	return fixtureDirtyPlan{}, nil
}

type fixtureDirtyPlan struct{}

func (fixtureDirtyPlan) Stage(*docstore.Tx, string) error { return nil }

func (writeFixturePorts) Visibility(context.Context, apix.Call, string, string) {}
func (writeFixturePorts) PeopleStats(context.Context, apix.Call)                {}

func mountConversationsWrite(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	fixture := writeFixturePorts{}
	store := conversationwritestore.Store{Docs: k.Docs, Clock: k.Clock, Dream: fixture, SearchIntents: true}
	var hints conversationwrites.Hints = fixture
	if k.Redis != nil {
		hints = conversationwritestore.Hints{Redis: k.Redis, Log: k.Log}
	}
	unit := conversationwrites.Unit(conversationwrites.Ports{
		Store: store, Heal: fixture, Hints: hints, View: renderConversationWrite, IndexedEdits: store.IndexedEditsReady(),
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

func renderConversationWrite(_ context.Context, _ apix.Call, row conversationwrites.Committed, kind conversationwrites.Kind) (map[string]any, error) {
	return conversationviews.RenderCommitted(row.Fields, conversationviews.RenderOptions{
		Version: row.Version, ApplyHold: kind == conversationwrites.Starred,
	})
}
