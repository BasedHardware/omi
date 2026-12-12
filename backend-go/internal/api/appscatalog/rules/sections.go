package rules

import "slices"

// The capability ids the catalog groups by.
const (
	CapPopular      = "popular"
	CapIntegration  = "external_integration"
	CapChat         = "chat"
	CapMemories     = "memories"
	CapNotification = "proactive_notification"
	CapTasks        = "tasks"
	CapPersona      = "persona"
)

// Option is one entry of a fixed id and title list.
type Option struct{ ID, Title string }

// Capabilities are the catalog's sections, in display order.
func Capabilities() []Option {
	return []Option{
		{CapPopular, "Featured"}, {CapIntegration, "Integrations"}, {CapChat, "Chat Assistants"},
		{CapMemories, "Summary Apps"}, {CapNotification, "Realtime Notifications"}, {CapTasks, "Tasks"},
	}
}

// Item is what sectioning, ranking and search need to know about one app. Index is the
// app's position in the caller's slice, so a rule returns positions and never copies apps.
type Item struct {
	Index                 int
	ID, Name, Description string
	Category              string
	Capabilities          []string
	// AuthSteps is the number of auth steps of the app's integration; zero without one.
	AuthSteps   int
	Popular     bool
	Installs    int64
	RatingAvg   *float64
	RatingCount int
}

func (it Item) has(capability string) bool { return slices.Contains(it.Capabilities, capability) }

func (it Item) integrationWithAuth() bool { return it.has(CapIntegration) && it.AuthSteps > 0 }

// IsNotification reports whether an app belongs to the notification section: it has the
// notification capability, or it is a simple integration (an integration with no auth
// steps that is neither a chat nor a memories app).
func IsNotification(it Item) bool {
	if it.has(CapNotification) {
		return true
	}
	return it.has(CapIntegration) && !it.integrationWithAuth() && !it.has(CapChat) && !it.has(CapMemories)
}

// Section returns the one section an app belongs to, or "" for none. Priority: notification,
// integration with auth steps, chat, memories without chat.
func Section(it Item) string {
	switch {
	case IsNotification(it):
		return CapNotification
	case it.integrationWithAuth():
		return CapIntegration
	case it.has(CapChat):
		return CapChat
	case it.has(CapMemories):
		return CapMemories
	default:
		return ""
	}
}

// Group is one section or category with its apps in display order.
type Group struct {
	Key   string
	Items []Item
}

// GroupBySection builds the grouped catalog. Popular apps form the first group, ordered by
// installs, and appear in no other group except notification, which lists every
// notification app. Every other group is ordered by score. Empty groups are left out; the
// order is Capabilities().
func GroupBySection(items []Item) []Group {
	bySection := map[string][]Item{}
	for _, it := range items {
		if it.Popular {
			bySection[CapPopular] = append(bySection[CapPopular], it)
		}
		switch section := Section(it); {
		case section == CapNotification:
			bySection[CapNotification] = append(bySection[CapNotification], it)
		case section != "" && !it.Popular:
			bySection[section] = append(bySection[section], it)
		}
	}
	var groups []Group
	for _, capability := range Capabilities() {
		members := bySection[capability.ID]
		if len(members) == 0 {
			continue
		}
		if capability.ID == CapPopular {
			members = ByInstalls(members)
		} else {
			members = ByScore(members)
		}
		groups = append(groups, Group{Key: capability.ID, Items: members})
	}
	return groups
}

// InSection filters apps for one capability page. Unlike the grouped view, a popular app
// stays on its own section's page.
func InSection(items []Item, capability string) []Item {
	var kept []Item
	if capability == "" {
		return kept
	}
	for _, it := range items {
		if capability == CapPopular {
			if it.Popular {
				kept = append(kept, it)
			}
			continue
		}
		if Section(it) == capability {
			kept = append(kept, it)
		}
	}
	return kept
}

// The master categories a capability page groups by.
const (
	masterTools      = "productivity-tools"
	masterWellness   = "personal-wellness"
	masterSocial     = "social-entertainment"
	masterClone      = "personality-clone"
	masterLifestyle  = "productivity-lifestyle"
	categoryFallback = "other"
)

// MasterCategories are the groups of a capability page, in display order. The chat page
// has its own set.
func MasterCategories(capability string) []Option {
	if capability == CapChat {
		return []Option{
			{masterClone, "Personality Clones"}, {masterLifestyle, "Productivity & Lifestyle"},
			{masterSocial, "Social & Entertainment"},
		}
	}
	return []Option{
		{masterTools, "Productivity & Tools"}, {masterWellness, "Personal & Lifestyle"},
		{masterSocial, "Social & Entertainment"},
	}
}

// MasterCategory maps an app's category to its master category on a capability page. An
// unknown or empty category takes the page's default.
func MasterCategory(capability, category string) string {
	if category == "" {
		category = categoryFallback
	}
	social := []string{"social-and-relationships", "entertainment-and-fun", "travel-and-exploration"}
	tools := []string{
		"personality-emulation", "education-and-learning", "productivity-and-organization",
		"utilities-and-tools", "financial", "shopping-and-commerce", "news-and-information",
	}
	switch {
	case slices.Contains(social, category):
		return masterSocial
	case capability == CapChat && category == "personality-emulation":
		return masterClone
	case capability == CapChat:
		return masterLifestyle
	case slices.Contains(tools, category):
		return masterTools
	default:
		return masterWellness
	}
}

// GroupByMasterCategory groups one capability's apps by master category, each ordered by
// score, in MasterCategories order, without empty groups.
func GroupByMasterCategory(items []Item, capability string) []Group {
	byCategory := map[string][]Item{}
	for _, it := range items {
		key := MasterCategory(capability, it.Category)
		byCategory[key] = append(byCategory[key], it)
	}
	var groups []Group
	for _, category := range MasterCategories(capability) {
		if members := byCategory[category.ID]; len(members) > 0 {
			groups = append(groups, Group{Key: category.ID, Items: ByScore(members)})
		}
	}
	return groups
}
