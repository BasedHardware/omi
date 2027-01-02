package rules_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func item(index int, id string, capabilities ...string) rules.Item {
	return rules.Item{Index: index, ID: id, Name: id, Capabilities: capabilities}
}

func ids(items []rules.Item) []string {
	out := make([]string, 0, len(items))
	for _, it := range items {
		out = append(out, it.ID)
	}
	return out
}

func TestSectionPicksOneSectionByPriority(t *testing.T) {
	t.Parallel()
	withAuth := func(it rules.Item) rules.Item { it.AuthSteps = 1; return it }
	cases := []struct {
		name string
		app  rules.Item
		want string
	}{
		{"a notification app is a notification app whatever else it does", item(0, "a", "proactive_notification", "chat"), rules.CapNotification},
		{"an integration with no auth steps and no chat or memories is a notification app", item(0, "a", "external_integration"), rules.CapNotification},
		{"an integration with auth steps is an integration", withAuth(item(0, "a", "external_integration", "chat")), rules.CapIntegration},
		{"a chat app with a plain integration is a chat app", item(0, "a", "external_integration", "chat"), rules.CapChat},
		{"a memories app without chat is a summary app", item(0, "a", "memories"), rules.CapMemories},
		{"a chat and memories app is a chat app", item(0, "a", "chat", "memories"), rules.CapChat},
		{"a persona alone belongs to no section", item(0, "a", "persona"), ""},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := rules.Section(c.app); got != c.want {
				t.Fatalf("Section = %q, want %q", got, c.want)
			}
		})
	}
}

func TestGroupBySectionPutsPopularFirstAndKeepsNotificationAppsInBoth(t *testing.T) {
	t.Parallel()
	popularChat := item(0, "popular-chat", "chat")
	popularChat.Popular, popularChat.Installs = true, 5
	popularNotify := item(1, "popular-notify", "proactive_notification")
	popularNotify.Popular, popularNotify.Installs = true, 9
	apps := []rules.Item{popularChat, popularNotify, item(2, "chat", "chat"), item(3, "summary", "memories"), item(4, "none", "persona")}
	groups := rules.GroupBySection(apps)
	want := map[string][]string{
		rules.CapPopular: {"popular-notify", "popular-chat"}, rules.CapChat: {"chat"},
		rules.CapMemories: {"summary"}, rules.CapNotification: {"popular-notify"},
	}
	order := make([]string, 0, len(groups))
	for _, group := range groups {
		order = append(order, group.Key)
		if got := ids(group.Items); !slices.Equal(got, want[group.Key]) {
			t.Fatalf("group %s = %v, want %v", group.Key, got, want[group.Key])
		}
	}
	if wantOrder := []string{rules.CapPopular, rules.CapChat, rules.CapMemories, rules.CapNotification}; !slices.Equal(order, wantOrder) {
		t.Fatalf("group order = %v, want %v", order, wantOrder)
	}
}

func TestInSectionKeepsPopularAppsOnTheirOwnPage(t *testing.T) {
	t.Parallel()
	popularChat := item(0, "popular-chat", "chat")
	popularChat.Popular = true
	apps := []rules.Item{popularChat, item(1, "chat", "chat"), item(2, "notify", "proactive_notification", "chat")}
	if got := ids(rules.InSection(apps, rules.CapChat)); !slices.Equal(got, []string{"popular-chat", "chat"}) {
		t.Fatalf("chat page = %v", got)
	}
	if got := ids(rules.InSection(apps, rules.CapPopular)); !slices.Equal(got, []string{"popular-chat"}) {
		t.Fatalf("popular page = %v", got)
	}
	if got := rules.InSection(apps, "unknown"); len(got) != 0 {
		t.Fatalf("an unknown capability has no apps, got %v", ids(got))
	}
	if got := rules.InSection(apps, ""); len(got) != 0 {
		t.Fatalf("an empty capability has no apps, got %v", ids(got))
	}
}

func TestMasterCategoryMapsEveryCategoryAndDefaultsTheRest(t *testing.T) {
	t.Parallel()
	cases := []struct{ capability, category, want string }{
		{"memories", "financial", "productivity-tools"},
		{"memories", "personality-emulation", "productivity-tools"},
		{"memories", "health-and-wellness", "personal-wellness"},
		{"memories", "travel-and-exploration", "social-entertainment"},
		{"memories", "", "personal-wellness"},
		{"memories", "made-up", "personal-wellness"},
		{"chat", "personality-emulation", "personality-clone"},
		{"chat", "financial", "productivity-lifestyle"},
		{"chat", "health-and-wellness", "productivity-lifestyle"},
		{"chat", "entertainment-and-fun", "social-entertainment"},
		{"chat", "made-up", "productivity-lifestyle"},
	}
	for _, c := range cases {
		if got := rules.MasterCategory(c.capability, c.category); got != c.want {
			t.Fatalf("MasterCategory(%q, %q) = %q, want %q", c.capability, c.category, got, c.want)
		}
	}
}

func TestGroupByMasterCategoryFollowsThePageOrderAndSkipsEmptyGroups(t *testing.T) {
	t.Parallel()
	social, clone := item(0, "social", "chat"), item(1, "clone", "chat")
	social.Category, clone.Category = "entertainment-and-fun", "personality-emulation"
	groups := rules.GroupByMasterCategory([]rules.Item{social, clone}, rules.CapChat)
	if len(groups) != 2 || groups[0].Key != "personality-clone" || groups[1].Key != "social-entertainment" {
		t.Fatalf("groups = %+v", groups)
	}
}
