package appscatalog_test

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

const (
	viewer   = "uid-test-viewer"
	creator  = "uid-test-owner"
	stranger = "uid-test-stranger"
)

// ports is a scripted stand-in for the unit's ports that records which were asked.
type ports struct {
	public, popular, own []map[string]any
	byID                 map[string]map[string]any
	installs             map[string]int64
	reviews              map[string][]rules.ReviewEntry
	enabled              []string
	access               []string
	grant                appscatalog.TesterGrant
	deleting             map[string]bool
	currentDeleting      map[string]bool
	checkedCreators      []string
	paid                 bool
	usage                appscatalog.Usage
	err, usageErr        error
	log                  []string
}

func build(t *testing.T, records []map[string]any) []appscatalog.App {
	t.Helper()
	apps := make([]appscatalog.App, 0, len(records))
	for _, record := range records {
		app, ok := appscatalog.BuildApp(record)
		if !ok {
			t.Fatalf("fixture %v is not a valid app", record["id"])
		}
		apps = append(apps, app)
	}
	return apps
}

type bench struct {
	t *testing.T
	*ports
}

func (b bench) snapshot(records []map[string]any, withReviews bool) appscatalog.Snapshot {
	snapshot := appscatalog.Snapshot{Apps: build(b.t, records), Installs: map[string]int64{}, Age: 7 * time.Second}
	if withReviews {
		snapshot.Ratings = map[string]appscatalog.Rating{}
	}
	for _, app := range snapshot.Apps {
		snapshot.Installs[app.ID] = b.installs[app.ID]
		if withReviews {
			average, count := rules.Rating(b.reviews[app.ID])
			snapshot.Ratings[app.ID] = appscatalog.Rating{Average: average, Count: count}
		}
	}
	return snapshot
}

func (b bench) Public(_ context.Context, _ apix.Call, withReviews bool) (appscatalog.Snapshot, error) {
	b.log = append(b.log, "public")
	return b.snapshot(b.public, withReviews), b.err
}

func (b bench) Popular(context.Context, apix.Call) (appscatalog.Snapshot, error) {
	return b.snapshot(b.popular, true), b.err
}

func (b bench) ByID(_ context.Context, _ apix.Call, id string) (appscatalog.App, bool, error) {
	record, found := b.byID[id]
	if !found {
		return appscatalog.App{}, false, b.err
	}
	app, ok := appscatalog.BuildApp(record)
	return app, ok, b.err
}

func (b bench) ByIDs(_ context.Context, _ apix.Call, ids []string) ([]appscatalog.App, error) {
	var records []map[string]any
	for _, id := range slices.Sorted(slices.Values(ids)) {
		record, found := b.byID[id]
		if !found {
			for _, rows := range [][]map[string]any{b.public, b.popular, b.own} {
				for _, row := range rows {
					if row["id"] == id {
						record = row
					}
				}
			}
		}
		if record != nil {
			records = append(records, record)
		}
	}
	return build(b.t, records), b.err
}

func (b bench) Enabled(context.Context, apix.Call) ([]string, error) { return b.enabled, b.err }

func (b bench) OwnApps(context.Context, apix.Call) ([]appscatalog.App, error) {
	return build(b.t, b.own), b.err
}

func (b bench) OwnUnlistedApps(ctx context.Context, call apix.Call) ([]appscatalog.App, error) {
	return b.OwnApps(ctx, call)
}

func (b bench) Tester(context.Context, apix.Call) (appscatalog.TesterGrant, error) {
	b.log = append(b.log, "tester")
	return b.grant, b.err
}

func (b bench) Access(context.Context, apix.Call, string) ([]string, error) { return b.access, b.err }

func (b bench) Paid(context.Context, apix.Call, string) (bool, error) { return b.paid, b.err }

func (b bench) Installs(_ context.Context, _ apix.Call, ids []string) (map[string]int64, error) {
	b.log = append(b.log, "installs:"+strings.Join(ids, ","))
	out := map[string]int64{}
	for _, id := range ids {
		out[id] = b.installs[id]
	}
	return out, b.err
}

func (b bench) Reviews(_ context.Context, _ apix.Call, ids []string) (map[string][]rules.ReviewEntry, error) {
	out := map[string][]rules.ReviewEntry{}
	for _, id := range ids {
		out[id] = b.reviews[id]
	}
	return out, b.err
}

func (b bench) Usage(context.Context, apix.Call, string) (appscatalog.Usage, error) {
	return b.usage, b.usageErr
}

func (b bench) CurrentDeleting(ctx context.Context, call apix.Call, uids []string) (map[string]bool, error) {
	if b.currentDeleting != nil {
		out := map[string]bool{}
		for _, uid := range uids {
			out[uid] = b.currentDeleting[uid]
		}
		return out, b.err
	}
	return b.Deleting(ctx, call, uids)
}

func (b bench) Deleting(_ context.Context, _ apix.Call, uids []string) (map[string]bool, error) {
	out := map[string]bool{}
	b.checkedCreators = append(b.checkedCreators, uids...)
	for _, uid := range uids {
		out[uid] = b.deleting[uid]
	}
	return out, b.err
}

func open(t *testing.T) bench {
	t.Helper()
	return bench{t: t, ports: &ports{byID: map[string]map[string]any{}, installs: map[string]int64{}, reviews: map[string][]rules.ReviewEntry{}}}
}

type request struct {
	pattern string
	as      string
	path    map[string]string
	query   map[string]string
	headers map[string]string
	config  appscatalog.Config
}

// do calls one route and returns its output with the body as JSON text.
func (b bench) do(r request) (apix.Output, string, error) {
	b.t.Helper()
	unit := appscatalog.Unit(appscatalog.Ports{Catalog: b, Viewer: b, Signals: b, Creators: b, Config: r.config})
	in := apix.Input{
		Path: func(name string) string { return r.path[name] },
		Query: func(name string) []string {
			if value, present := r.query[name]; present {
				return []string{value}
			}
			return nil
		},
		Header: func(name string) string { return r.headers[name] },
	}
	for _, route := range unit.Routes {
		if route.Pattern != r.pattern {
			continue
		}
		call := apitest.CallForTest(b.t, r.as)
		if route.Policy.OptionalFirebaseAudience {
			call = apixtest.NewCall(b.t.Context(), b.t, apixtest.Spec{
				Principal: apix.Principal{Class: apix.AuthNone}, AudienceUID: r.as,
				Unit: unit.Name, Method: route.Method, Pattern: route.Pattern,
			})
		}
		out, err := route.Handle(b.t.Context(), call, in)
		var raw strings.Builder
		encoder := json.NewEncoder(&raw)
		encoder.SetEscapeHTML(false)
		if marshalErr := encoder.Encode(out.Body); marshalErr != nil {
			b.t.Fatal(marshalErr)
		}
		return out, strings.TrimSuffix(raw.String(), "\n"), err
	}
	b.t.Fatalf("no route %s", r.pattern)
	return apix.Output{}, "", nil
}

// ids returns the app ids in a JSON list or in the data of a page, in order.
func listedIDs(t *testing.T, body string) []string {
	t.Helper()
	var list []struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal([]byte(body), &list); err != nil {
		var paged struct {
			Data []struct {
				ID string `json:"id"`
			} `json:"data"`
		}
		if pagedErr := json.Unmarshal([]byte(body), &paged); pagedErr != nil {
			t.Fatalf("body is neither a list nor a page: %s", body)
		}
		list = paged.Data
	}
	out := make([]string, 0, len(list))
	for _, item := range list {
		out = append(out, item.ID)
	}
	return out
}

func refusalOf(t *testing.T, err error) *apix.Error {
	t.Helper()
	var refusal *apix.Error
	if !errors.As(err, &refusal) {
		t.Fatalf("want an *apix.Error, got %v", err)
	}
	return refusal
}
