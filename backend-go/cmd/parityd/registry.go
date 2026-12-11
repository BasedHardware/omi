package main

import "sort"

// unitFactory builds one unit for one case from the kit. It runs again on every reset, so a
// unit holds no state across cases.
type unitFactory func(k *Kit) (Mount, error)

var registered = map[string]unitFactory{
	"task-integrations":   mountTaskintegrations,
	"support-admin":       mountSupportAdmin,
	"screen-frames":       mountScreenframes,
	"insights":            mountInsights,
	"integrations":        mountIntegrations,
	"developer-api":       mountDeveloper,
	"chat-sessions":       mountChatSessions,
	"action-items":        mountActionItems,
	"apps-catalog":        mountAppsCatalog,
	"authsession":         mountAuthSession,
	"conversations-read":  mountConversationsRead,
	"conversations-write": mountConversationsWrite,
	"edge":                mountEdge,
	"entitlements":        mountEntitlements,
	"folders":             mountFolders,
	"goals":               mountGoals,
	"memories":            mountMemories,
	"phone-calls":         mountPhoneCalls,
	"payments":            mountPayments,
	"pilot":               mountPilot,
	"review":              mountReview,
	"staged-tasks":        mountStagedTasks,
	"telemetry":           mountTelemetry,
	"updates":             mountUpdates,
	"user-content":        mountUserContent,
	"user-notifications":  mountUserNotifications,
	"users":               mountUsers,
	"workstreams":         mountWorkstreams,
}

func unitIDs() []string {
	ids := make([]string, 0, len(registered))
	for id := range registered {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}
