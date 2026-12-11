package main

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountConversationwrites(b *builder) (apix.Unit, error) {
	indexIntents, _ := b.Env("CONVERSATION_SEARCH_INDEX_INTENTS")
	docs := conversationwritestore.Store{Docs: b.Docs, Clock: b.Clock, SearchIntents: indexIntents == "true"}
	var hints conversationwrites.Hints
	if b.Redis != nil {
		hints = conversationwritestore.Hints{Redis: b.Redis, Log: b.Log}
	}
	// The recovery and Dream owners supply the production adapters. An environment
	// setting alone cannot stand in for either one.
	return conversationwrites.Unit(conversationwrites.Ports{
		Store: docs, Hints: hints, View: renderConversationWrite, IndexedEdits: docs.IndexedEditsReady(),
	}), nil
}

func renderConversationWrite(_ context.Context, _ apix.Call, row conversationwrites.Committed, kind conversationwrites.Kind) (map[string]any, error) {
	return conversationviews.RenderCommitted(row.Fields, conversationviews.RenderOptions{
		Version: row.Version, ApplyHold: kind == conversationwrites.Starred,
	})
}
