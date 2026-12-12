package appscatalog

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Categories are the app categories a creator chooses from, in display order.
func Categories() []rules.Option {
	return []rules.Option{
		{ID: "conversation-analysis", Title: "Conversation Analysis"},
		{ID: "personality-emulation", Title: "Personality Clone"},
		{ID: "health-and-wellness", Title: "Health"},
		{ID: "education-and-learning", Title: "Education"},
		{ID: "communication-improvement", Title: "Communication"},
		{ID: "emotional-and-mental-support", Title: "Emotional Support"},
		{ID: "productivity-and-organization", Title: "Productivity"},
		{ID: "entertainment-and-fun", Title: "Entertainment"},
		{ID: "financial", Title: "Financial"},
		{ID: "travel-and-exploration", Title: "Travel"},
		{ID: "safety-and-security", Title: "Safety"},
		{ID: "shopping-and-commerce", Title: "Shopping"},
		{ID: "social-and-relationships", Title: "Social"},
		{ID: "news-and-information", Title: "News"},
		{ID: "utilities-and-tools", Title: "Utilities"},
		{ID: "other", Title: "Other"},
	}
}

// categoryTitle names a category for the catalog, which also knows "popular".
func categoryTitle(id string) string {
	if id == rules.CapPopular {
		return "Popular"
	}
	for _, category := range Categories() {
		if category.ID == id {
			return category.Title
		}
	}
	return rules.CategoryTitle(id)
}

// NotificationScopes are the scopes a notification app may ask for.
func NotificationScopes() []rules.Option {
	return []rules.Option{
		{ID: "user_name", Title: "User Name"}, {ID: "user_facts", Title: "User Memories"},
		{ID: "user_context", Title: "User Conversations"}, {ID: "user_chat", Title: "User Chat"},
	}
}

func paymentPlans() []rules.Option {
	return []rules.Option{{ID: "monthly_recurring", Title: "Monthly Recurring"}}
}

// capabilityAction is one action an integration may be granted.
type capabilityAction struct{ id, title, description string }

// capability is one entry of GET /v1/app-capabilities.
type capability struct {
	option           rules.Option
	triggers, scopes []rules.Option
	actions          []capabilityAction
}

const importDocURL = "https://docs.omi.me/doc/developer/apps/Import"

func capabilities() []capability {
	return []capability{
		{option: rules.Option{ID: "chat", Title: "Chat"}},
		{option: rules.Option{ID: "memories", Title: "Conversations"}},
		{
			option: rules.Option{ID: "external_integration", Title: "External Integration"},
			triggers: []rules.Option{
				{ID: "audio_bytes", Title: "Audio Bytes"}, {ID: "memory_creation", Title: "Conversation Creation"},
				{ID: "transcript_processed", Title: "Transcript Processed"},
			},
			actions: []capabilityAction{
				{"create_conversation", "Create conversations", "Extend user conversations by making a POST request to the OMI System."},
				{"create_facts", "Create memories", "Create new memories for the user through the OMI System."},
				{"read_conversations", "Read conversations", "Access and read all user conversations through the OMI System. This gives the app access to all conversation history."},
				{"read_memories", "Read memories", "Access and read all user memories through the OMI System. This gives the app access to all stored memories."},
				{"read_tasks", "Read tasks", "Access and read all user tasks (to-dos) through the OMI System. This gives the app access to all stored tasks."},
			},
		},
		{
			option: rules.Option{ID: "proactive_notification", Title: "Notification"},
			scopes: []rules.Option{
				{ID: "user_name", Title: "User Name"}, {ID: "user_facts", Title: "User Facts"},
				{ID: "user_context", Title: "User Conversations"}, {ID: "user_chat", Title: "User Chat"},
			},
		},
	}
}

// fixed returns a handler for a list that never changes.
func fixed[T any](value func() T) func(context.Context, apix.Call, struct{}) (T, error) {
	return func(context.Context, apix.Call, struct{}) (T, error) { return value(), nil }
}
