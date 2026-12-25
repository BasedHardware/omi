package appscatalog_test

import (
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func search(query map[string]string) request {
	return request{pattern: "/v2/apps/search", as: viewer, query: query}
}

func TestSearchMatchesNameOrDescriptionAndRanksNameMatchesFirst(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{
		stored("mentions", func(f map[string]any) { f["name"], f["description"] = "Notes", "Sends notes to Slack" }),
		stored("exact", func(f map[string]any) { f["name"] = "slack" }),
		stored("prefix", func(f map[string]any) { f["name"] = "Slackbot" }),
		stored("unrelated", nil),
		stored("persona", func(f map[string]any) { f["name"], f["capabilities"] = "Slack persona", []any{"persona"} }),
	}
	b.installs["mentions"], b.enabled = 5000, []string{"prefix"}
	_, body, err := b.do(search(map[string]string{"q": "  SLACK "}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"exact", "prefix", "mentions"}) {
		t.Fatalf("results = %s, %v", body, err)
	}
	if !strings.Contains(body, `"pagination":{"total":3,"count":3,"offset":0,"limit":20,"hasNext":false,"hasPrevious":false,"links":null}`) ||
		!strings.HasSuffix(body, `"filters":{"query":"  SLACK ","category":null,"rating":null,"capability":null,"sort":"name","my_apps":null,"installed_apps":null}}`) ||
		strings.Count(body, `"enabled":true`) != 1 || !strings.Contains(body, `"rating_avg":null`) {
		t.Fatalf("page and echoed filters: %s", body)
	}
}

func TestSearchFiltersByCategoryCapabilityAndRating(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{
		stored("finance-chat", func(f map[string]any) { f["category"] = "financial" }),
		stored("finance-summary", func(f map[string]any) { f["category"], f["capabilities"] = "financial", []any{"memories"} }),
		stored("other-chat", nil),
	}
	b.reviews["finance-chat"] = []rules.ReviewEntry{entry(stranger, 2, "meh")}
	b.reviews["other-chat"] = []rules.ReviewEntry{entry(stranger, 5, "wow")}
	_, body, err := b.do(search(map[string]string{"category": "financial", "capability": "chat"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"finance-chat"}) {
		t.Fatalf("category and capability: %s, %v", body, err)
	}
	_, body, err = b.do(search(map[string]string{"rating": "4", "sort": "rating_desc"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"other-chat"}) || !strings.Contains(body, `"rating":4.0`) ||
		!strings.Contains(body, `"sort":"rating_desc"`) {
		t.Fatalf("minimum rating: %s, %v", body, err)
	}
	_, body, err = b.do(search(map[string]string{"category": "", "capability": ""}))
	if err != nil || len(listedIDs(t, body)) != 3 || !strings.Contains(body, `"category":"","rating":null,"capability":""`) {
		t.Fatalf("an empty filter filters nothing and is echoed: %s, %v", body, err)
	}
}

func TestSearchMyAppsStartsFromTheViewersOwnApps(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("public", nil)}
	b.own = []map[string]any{
		stored("mine-private", private(viewer)), stored("mine-persona", func(f map[string]any) { f["uid"], f["capabilities"] = viewer, []any{"persona"} }),
	}
	_, body, err := b.do(search(map[string]string{"my_apps": "true"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"mine-private"}) || slices.Contains(b.log, "public") {
		t.Fatalf("my apps: %s, %v, %v", body, err, b.log)
	}
	_, body, err = b.do(search(map[string]string{"my_apps": "true", "installed_apps": "true"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"mine-persona", "mine-private"}) {
		t.Fatalf("my apps with installed keeps the persona: %s, %v", body, err)
	}
}

func TestSearchMineAndInstalledAboveTheIDLimit(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.own = []map[string]any{stored("enabled", private(viewer)), stored("other", private(viewer))}
	b.enabled = []string{"enabled"}
	for i := range rules.InstalledByIDLimit {
		b.enabled = append(b.enabled, "filler-"+strconv.Itoa(i))
	}
	_, body, err := b.do(search(map[string]string{"my_apps": "true", "installed_apps": "true"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"enabled"}) {
		t.Fatalf("combined filters above the limit: %s, %v", body, err)
	}
}

func TestSearchInstalledLooksUpEnabledAppsById(t *testing.T) {
	t.Parallel()
	b := open(t)
	_, body, err := b.do(search(map[string]string{"installed_apps": "true"}))
	if err != nil || len(listedIDs(t, body)) != 0 {
		t.Fatalf("a viewer with nothing enabled has nothing installed: %s, %v", body, err)
	}
	b.byID["installed"] = stored("installed", nil)
	b.byID["persona"] = stored("persona", func(f map[string]any) { f["capabilities"] = []any{"persona"} })
	b.byID["mcp-private"] = stored("mcp-private", func(f map[string]any) {
		f["private"], f["external_integration"] = true, map[string]any{"mcp_server_url": "https://mcp.example.test"}
	})
	b.byID["not-enabled"] = stored("not-enabled", nil)
	b.enabled = []string{"installed", "persona", "mcp-private", "gone"}
	_, body, err = b.do(search(map[string]string{"installed_apps": "true"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"installed", "persona"}) {
		t.Fatalf("installed: %s, %v", body, err)
	}
}

func TestSearchInstalledAboveTheIdLimitStartsFromThePublicSetAndOwnApps(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{stored("public-enabled", nil), stored("public-other", nil)}
	b.own = []map[string]any{stored("mine-enabled", private(viewer)), stored("mine-other", private(viewer))}
	b.byID["foreign-private"] = stored("foreign-private", private(stranger))
	b.enabled = []string{"public-enabled", "mine-enabled", "foreign-private"}
	for i := range rules.InstalledByIDLimit {
		b.enabled = append(b.enabled, "filler-"+strconv.Itoa(i))
	}
	_, body, err := b.do(search(map[string]string{"installed_apps": "true"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"mine-enabled", "public-enabled"}) {
		t.Fatalf("installed above the limit: %s, %v", body, err)
	}
}

func TestSearchChecksOnlyCreatorsOfMatchingCandidates(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.public = []map[string]any{
		stored("first", owned(creator)), stored("second", owned(creator)),
		stored("third", owned(stranger)),
		stored("excluded", func(f map[string]any) { f["category"], f["uid"] = "financial", "unrelated" }),
	}
	b.deleting = map[string]bool{stranger: true}
	_, body, err := b.do(search(map[string]string{"category": "other"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"first", "second"}) || !slices.Equal(b.checkedCreators, []string{creator, stranger}) {
		t.Fatalf("checked %v, results %s, err %v", b.checkedCreators, body, err)
	}
}

func TestSearchPagesItsResults(t *testing.T) {
	t.Parallel()
	b := open(t)
	for _, id := range []string{"c", "a", "b"} {
		b.public = append(b.public, stored(id, nil))
	}
	_, body, err := b.do(search(map[string]string{"limit": "2", "offset": "2"}))
	if err != nil || !slices.Equal(listedIDs(t, body), []string{"c"}) ||
		!strings.Contains(body, `"pagination":{"total":3,"count":1,"offset":2,"limit":2,"hasNext":false,"hasPrevious":true,"links":null}`) {
		t.Fatalf("page = %s, %v", body, err)
	}
	_, _, err = b.do(search(map[string]string{"rating": "6", "my_apps": "perhaps"}))
	if refusal := refusalOf(t, err); refusal.Status != 422 {
		t.Fatalf("refusal = %+v", refusal)
	}
}
