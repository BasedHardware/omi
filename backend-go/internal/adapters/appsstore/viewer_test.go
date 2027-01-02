package appsstore_test

import (
	"errors"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errEnded = errors.New("test: the request has ended")

// docstoreEnded is a call whose request has ended.
type docstoreEnded struct{ apix.Call }

func (docstoreEnded) Err() error     { return errEnded }
func (docstoreEnded) Tenant() string { return "uid-test-ended" }

func TestOwnAppsReturnsEveryAppTheViewerCreatedAndNoOneElses(t *testing.T) {
	t.Parallel()
	b := open(t)
	viewer := b.uid("viewer")
	private := b.app("a-private", func(f map[string]any) { f["uid"], f["private"], f["approved"] = viewer, true, false })
	public := b.app("b-public", func(f map[string]any) { f["uid"] = viewer })
	b.app("c-foreign", func(f map[string]any) { f["private"] = true })
	pending := b.app("d-pending", func(f map[string]any) { f["uid"], f["approved"] = viewer, false })
	b.app("e-malformed", func(f map[string]any) { f["uid"] = viewer; delete(f, "category") })
	apps, err := b.store.OwnApps(t.Context(), b.call(viewer))
	if err != nil || !slices.Equal(appIDs(apps), []string{private, public, pending}) {
		t.Fatalf("own apps = %v, %v", appIDs(apps), err)
	}
	unlisted, err := b.store.OwnUnlistedApps(t.Context(), b.call(viewer))
	if err != nil || !slices.Equal(appIDs(unlisted), []string{private, pending}) {
		t.Fatalf("unlisted own apps = %v, %v", appIDs(unlisted), err)
	}
	if _, err := b.store.OwnApps(t.Context(), b.call("")); err == nil {
		t.Fatal("a call with no tenant owns nothing and is refused")
	}
}

func TestTesterReadsTheViewersGrantInsideTheDeletionFence(t *testing.T) {
	t.Parallel()
	b := open(t)
	viewer := b.uid("tester")
	grant, err := b.store.Tester(t.Context(), b.call(viewer))
	if err != nil || grant.Is || grant.Apps != nil {
		t.Fatalf("no document is no grant: %+v, %v", grant, err)
	}
	b.put("testers", viewer, map[string]any{"uid": viewer, "apps": []any{"app-1", "app-2"}})
	grant, err = b.store.Tester(t.Context(), b.call(viewer))
	if err != nil || !grant.Is || !slices.Equal(grant.Apps, []string{"app-1", "app-2"}) {
		t.Fatalf("grant = %+v, %v", grant, err)
	}
	b.put(docstore.MarkerCollection, viewer, map[string]any{"wipe_status": "wipe_in_progress"})
	if _, err = b.store.Tester(t.Context(), b.call(viewer)); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("a viewer being deleted is refused by the store: %v", err)
	}
}

func TestByIDReadsTheFullDocumentAndByIDsChunksItsQuery(t *testing.T) {
	t.Parallel()
	b := open(t)
	viewer := b.uid("viewer")
	full := b.app("full", func(f map[string]any) {
		f["chat_prompt"], f["email"], f["client_secret"] = "be helpful", "owner@example.test", "s3cret"
	})
	app, found, err := b.store.ByID(t.Context(), b.call(viewer), full)
	if err != nil || !found || *app.Detail.ChatPrompt != "be helpful" || *app.Detail.Email != "owner@example.test" {
		t.Fatalf("detail = %+v, %v, %v", app.Detail, found, err)
	}
	for _, missing := range []string{b.id("absent"), "has/slash"} {
		if _, found, err = b.store.ByID(t.Context(), b.call(viewer), missing); err != nil || found {
			t.Fatalf("ByID(%q) = %v, %v", missing, found, err)
		}
	}
	bad := b.app("bad", func(f map[string]any) { delete(f, "author") })
	if _, found, err = b.store.ByID(t.Context(), b.call(viewer), bad); err != nil || found {
		t.Fatalf("a document the model refuses is not found: %v, %v", found, err)
	}
	var ids, want []string
	for i := range 35 {
		ids = append(ids, b.app("n"+strconv.Itoa(100+i), nil))
	}
	want = append(want, ids...)
	apps, err := b.store.ByIDs(t.Context(), b.call(viewer), append(ids, b.id("absent")))
	if err != nil || !slices.Equal(appIDs(apps), want) {
		t.Fatalf("ByIDs returned %d of %d apps, %v", len(apps), len(want), err)
	}
}

func TestViewerRedisReadsAreKeyedByTheTenant(t *testing.T) {
	t.Parallel()
	b := open(t)
	viewer, other := b.uid("viewer"), b.uid("other")
	key := "users:" + viewer + ":app_grants"
	b.do("HSET", key, "app-1", `["capability:chat"]`)
	t.Cleanup(func() { b.do("DEL", key) })
	if grant, err := b.store.Access(t.Context(), b.call(viewer), "app-1"); err != nil || !slices.Equal(grant, []string{"capability:chat"}) {
		t.Fatalf("grant %v: %v", grant, err)
	}
	if grant, err := b.store.Access(t.Context(), b.call(other), "app-1"); err != nil || grant != nil {
		t.Fatalf("other grant %v: %v", grant, err)
	}
	b.do("SADD", "users:"+viewer+":enabled_plugins", "app-1")
	b.do("SET", "users:"+viewer+":paid_apps:app-1", "app-1")
	t.Cleanup(func() { b.do("DEL", "users:"+viewer+":enabled_plugins", "users:"+viewer+":paid_apps:app-1") })
	enabled, err := b.store.Enabled(t.Context(), b.call(viewer))
	if err != nil || !slices.Equal(enabled, []string{"app-1"}) {
		t.Fatalf("enabled = %v, %v", enabled, err)
	}
	if enabled, err = b.store.Enabled(t.Context(), b.call(other)); err != nil || len(enabled) != 0 {
		t.Fatalf("another viewer has nothing enabled: %v, %v", enabled, err)
	}
	if paid, paidErr := b.store.Paid(t.Context(), b.call(viewer), "app-1"); paidErr != nil || !paid {
		t.Fatalf("paid = %v, %v", paid, paidErr)
	}
	if paid, paidErr := b.store.Paid(t.Context(), b.call(other), "app-1"); paidErr != nil || paid {
		t.Fatalf("another viewer has not paid: %v, %v", paid, paidErr)
	}
}

func TestSignalsReadCountersReviewsAndCachedUsage(t *testing.T) {
	t.Parallel()
	b := open(t)
	a, drifted, none := b.id("a"), b.id("drifted"), b.id("none")
	b.do("SET", "plugins:"+a+":installs", "12")
	b.do("SET", "plugins:"+drifted+":installs", "-4")
	b.do("SET", "plugins:"+a+":reviews", `{"uid-test-z":{"score":5,"review":"first"},"uid-test-a":{"score":1,"review":"second"}}`)
	b.do("SET", "plugins:"+drifted+":reviews", `not json`)
	b.do("SET", "apps:"+a+":money_made", "12.5")
	b.do("SET", "apps:"+a+":usage_count", "300")
	t.Cleanup(func() {
		b.do("DEL", "plugins:"+a+":installs", "plugins:"+drifted+":installs", "plugins:"+a+":reviews",
			"plugins:"+drifted+":reviews", "plugins:"+none+":reviews", "apps:"+a+":money_made", "apps:"+a+":usage_count")
	})
	call := b.call(b.uid("viewer"))
	installs, err := b.store.Installs(t.Context(), call, []string{a, drifted, none})
	if err != nil || installs[a] != 12 || installs[drifted] != 0 || installs[none] != 0 {
		t.Fatalf("installs = %v, %v", installs, err)
	}
	reviews, err := b.store.Reviews(t.Context(), call, []string{a, drifted, none})
	if err != nil || len(reviews[a]) != 2 || reviews[a][0].Reviewer != "uid-test-z" || reviews[a][1].Fields["review"] != "second" ||
		len(reviews[drifted]) != 0 || len(reviews[none]) != 0 {
		t.Fatalf("reviews keep their stored order: %+v, %v", reviews, err)
	}
	usage, err := b.store.Usage(t.Context(), call, a)
	if err != nil || usage != (appscatalog.Usage{MoneyMade: 12.5, Count: 300}) {
		t.Fatalf("usage = %+v, %v", usage, err)
	}
	if usage, err = b.store.Usage(t.Context(), call, none); err != nil || usage != (appscatalog.Usage{}) {
		t.Fatalf("uncached empty history = %+v, %v", usage, err)
	}
	if empty, emptyErr := b.store.Installs(t.Context(), call, nil); emptyErr != nil || len(empty) != 0 {
		t.Fatalf("no ids reads nothing: %v, %v", empty, emptyErr)
	}
}

// A missing review key is unknown, not empty: the catalog reads the app's reviews from
// Firestore and caches them, an app with none as {}.
func TestReviewsOnAMissingKeyReadFirestore(t *testing.T) {
	t.Parallel()
	b := open(t)
	reviewed, empty := b.id("reviewed"), b.id("empty")
	t.Cleanup(func() { b.do("DEL", "plugins:"+reviewed+":reviews", "plugins:"+empty+":reviews") })
	b.put("plugins_data", reviewed, map[string]any{"score": 2, "review": "b", "uid": b.uid("b")}, "reviews", b.uid("b"))
	b.put("plugins_data", reviewed, map[string]any{"score": 5, "review": "a", "uid": b.uid("a")}, "reviews", b.uid("a"))

	reviews, err := b.store.Reviews(t.Context(), b.call(b.uid("viewer")), []string{reviewed, empty})
	if err != nil || len(reviews[reviewed]) != 2 || reviews[reviewed][0].Reviewer != b.uid("a") ||
		reviews[reviewed][1].Fields["review"] != "b" || len(reviews[empty]) != 0 {
		t.Fatalf("reviews = %+v, %v", reviews, err)
	}
	if cached := b.do("GET", "plugins:"+reviewed+":reviews").Str; !strings.Contains(cached, b.uid("a")) {
		t.Fatalf("snapshot not cached: %q", cached)
	}
	if cached := b.do("GET", "plugins:"+empty+":reviews").Str; cached != "{}" {
		t.Fatalf("an app with no reviews is cached empty: %q", cached)
	}
	if ttl := b.do("TTL", "plugins:"+reviewed+":reviews").Int; ttl <= 0 || ttl > 21600 {
		t.Fatalf("ttl = %d", ttl)
	}
}

func TestUsageRefreshesOnlyMissingCounters(t *testing.T) {
	t.Parallel()
	b := open(t)
	app := b.id("usage")
	countKey := "apps:" + app + ":usage_count"
	moneyKey := "apps:" + app + ":money_made"
	t.Cleanup(func() { b.do("DEL", countKey, moneyKey) })
	for id, kind := range []string{
		"memory_created_external_integration",
		"memory_created_prompt",
		"chat_message_sent",
		"transcript_processed_external_integration",
	} {
		b.put("plugins", app, map[string]any{"type": kind}, "usage_history", strconv.Itoa(id))
	}

	b.do("SET", countKey, "99")
	call := b.call(b.uid("viewer"))
	usage, err := b.store.Usage(t.Context(), call, app)
	if err != nil || usage != (appscatalog.Usage{MoneyMade: 0.03, Count: 99}) {
		t.Fatalf("money cache miss = %+v, %v", usage, err)
	}

	if money := b.do("GET", moneyKey).Str; money != "0.03" {
		t.Fatalf("refreshed Redis money = %q", money)
	}

	b.do("SET", moneyKey, "12.50")
	b.do("DEL", countKey)
	usage, err = b.store.Usage(t.Context(), call, app)
	if err != nil || usage != (appscatalog.Usage{MoneyMade: 12.5, Count: 4}) {
		t.Fatalf("usage cache miss = %+v, %v", usage, err)
	}
	if count := b.do("GET", countKey).Str; count != "4" {
		t.Fatalf("refreshed Redis count = %q", count)
	}
}

// Not parallel: it counts Firestore reads.
func TestDeletingRemembersAMarkerForItsLifetimeAndTreatsRestoredAsNotDeleting(t *testing.T) {
	b := openSerial(t)
	leaving, restored, staying := b.uid("leaving"), b.uid("restored"), b.uid("staying")
	b.put(docstore.MarkerCollection, leaving, map[string]any{"wipe_status": "wipe_in_progress"})
	b.put(docstore.MarkerCollection, restored, map[string]any{"wipe_status": "cancelled"})
	uids := []string{leaving, restored, staying}
	var blocked map[string]bool
	var err error
	cold := b.counted(func() { blocked, err = b.store.Deleting(t.Context(), b.call(""), uids) })
	if err != nil || !blocked[leaving] || blocked[restored] || blocked[staying] || cold != 3 {
		t.Fatalf("blocked = %v after %d reads, %v", blocked, cold, err)
	}
	b.remove(docstore.MarkerCollection, leaving)
	b.clock.advance(appsstore.MarkerTTL - time.Second)
	warm := b.counted(func() { blocked, err = b.store.Deleting(t.Context(), b.call(""), uids) })
	if err != nil || !blocked[leaving] || warm != 0 {
		t.Fatalf("inside its lifetime a marker is remembered: %v after %d reads, %v", blocked, warm, err)
	}
	b.put(docstore.MarkerCollection, staying, map[string]any{"wipe_status": "wipe_in_progress"})
	if live, liveErr := b.store.CurrentDeleting(t.Context(), b.call(""), uids); liveErr != nil || live[leaving] || !live[staying] {
		t.Fatalf("live markers = %v, %v", live, liveErr)
	}
	b.clock.advance(2 * time.Second)
	if blocked, err = b.store.Deleting(t.Context(), b.call(""), uids); err != nil || blocked[leaving] {
		t.Fatalf("after it the marker is read again: %v, %v", blocked, err)
	}
}
