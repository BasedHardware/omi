package taskspacestail

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Integration holds private connection fields and explicit selection removals.
type Integration struct {
	Connected bool
	Fields    map[string]string
	Clear     []string
}

// Integrations persists tenant-scoped connections and preferences.
type Integrations interface {
	Default(context.Context, apix.Call, string) error
	Save(context.Context, apix.Call, string, Integration) error
	Delete(context.Context, apix.Call, string) (bool, error)
	Read(context.Context, apix.Call, string) (Integration, bool, error)
}

// Task is the provider-independent task creation request.
type Task struct {
	Title       *string `json:"title"`
	Description *string `json:"description"`
	DueDate     *string `json:"due_date"`
}

// TaskResult separates provider failure codes from public error text.
type TaskResult struct {
	Success   bool
	ID, Error *string
	Code      string
}

// Listing identifies a resource, its parent and a provider pagination cursor.
type Listing struct{ Resource, Parent, Offset string }

// Page is a single response from a provider listing.
type Page struct {
	Items  []Document
	More   bool
	Offset string
	Status int
}

// Provider owns exchange, optional profile enrichment, refresh and external requests.
// The final argument is the operation identity. Return only client-safe errors in TaskResult.
type Provider interface {
	Exchange(context.Context, apix.Call, string, string, string) (Integration, error)
	Create(context.Context, apix.Call, Integration, Task, string) (TaskResult, error)
	List(context.Context, apix.Call, Integration, Listing, string) (Page, error)
}

const root = "/v1/task-integrations/"

type change struct {
	app   string
	value Integration
}

func (d Dependencies) integrations() []apix.Route {
	r := []apix.Route{
		route("PUT", root+"default", policy(true), defaultApp, d.setDefault),
		route("PUT", root+"{app_key}", policy(true), decodeChange, d.save),
		route("DELETE", root+"{app_key}", policy(false), appKey, d.remove),
		route("GET", root+"{app_key}/oauth-url", policy(false), appKey, d.authorize),
		route("POST", root+"{app_key}/tasks", policy(true), decodeTask, d.create),
	}
	for _, l := range []listing{
		{"asana", "workspaces", ""}, {"asana", "projects", "workspace_gid"},
		{"clickup", "teams", ""}, {"clickup", "spaces", "team_id"}, {"clickup", "lists", "space_id"},
	} {
		path := root + l.app + "/" + l.resource
		if l.param != "" {
			path += "/{" + l.param + "}"
		}
		r = append(r, route("GET", path, policy(false), l.parse, d.list))
	}
	p := policy(false)
	p.Auth = []apix.AuthClass{apix.AuthNone}
	p.Deletion = apix.GateNone
	p.Surface = apix.SurfaceOAuth
	p.DataDomain = apix.DomainCredentials
	for _, app := range []string{"todoist", "asana", "google_tasks", "clickup"} {
		r = append(r, route("GET", callbackPath(app), p, func(in apix.Input) (callback, *apix.Error) {
			return callback{app, last(in, "state"), last(in, "code")}, nil
		}, d.callback))
	}
	return r
}

func appKey(in apix.Input) (string, *apix.Error) { return in.Path("app_key"), nil }
func defaultApp(in apix.Input) (string, *apix.Error) {
	var b struct {
		App *string `json:"app_key"`
	}
	if !decode(in, &b, false) || b.App == nil {
		return "", invalid("body", "app_key")
	}
	return *b.App, nil
}

func decodeChange(in apix.Input) (change, *apix.Error) {
	var data map[string]json.RawMessage
	v := Integration{Connected: true, Fields: map[string]string{}}
	if !decode(in, &data, false) {
		return change{}, invalid("body", "integration")
	}
	for k, raw := range data {
		switch k {
		case "connected":
			if string(raw) == "null" || json.Unmarshal(raw, &v.Connected) != nil {
				return change{}, invalid("body", k)
			}
			continue
		case "access_token", "refresh_token", "user_gid", "user_id":
			if string(raw) == "null" {
				continue
			}
		case "workspace_gid", "workspace_name", "project_gid", "project_name", "default_list_id", "default_list_title", "team_id", "team_name", "space_id", "space_name", "list_id", "list_name":
			if string(raw) == "null" {
				v.Clear = append(v.Clear, k)
				continue
			}
		default:
			continue
		}
		var value string
		if json.Unmarshal(raw, &value) != nil {
			return change{}, invalid("body", k)
		}
		v.Fields[k] = value
	}
	return change{in.Path("app_key"), v}, nil
}

func (d Dependencies) setDefault(ctx context.Context, c apix.Call, app string) (apix.Output, error) {
	return body(Document{"default_app": app}), d.Store.Default(ctx, c, app)
}

func (d Dependencies) save(ctx context.Context, c apix.Call, v change) (apix.Output, error) {
	return body(Document{"status": "ok", "app_key": v.app}), d.Store.Save(ctx, c, v.app, v.value)
}

func (d Dependencies) remove(ctx context.Context, c apix.Call, app string) (apix.Output, error) {
	ok, err := d.Store.Delete(ctx, c, app)
	if err == nil && !ok {
		return apix.Output{}, refuse(404, "Task integration not found")
	}
	return apix.Output{Status: 204}, err
}

type taskRequest struct {
	app  string
	task Task
}

func decodeTask(in apix.Input) (taskRequest, *apix.Error) {
	var t Task
	if !decode(in, &t, false) || t.Title == nil {
		return taskRequest{}, invalid("body", "title")
	}
	return taskRequest{in.Path("app_key"), t}, nil
}

func validDate(value *string) bool {
	if value == nil || *value == "" {
		return true
	}
	for _, layout := range []string{time.RFC3339Nano, time.DateOnly, "2006-01-02T15:04:05", "2006-01-02T15:04", "2006-01-02 15:04:05", "2006-01-02T15:04Z07:00"} {
		if _, err := time.Parse(layout, *value); err == nil {
			return true
		}
	}
	return false
}

func (d Dependencies) create(ctx context.Context, c apix.Call, r taskRequest) (apix.Output, error) {
	v, ok, err := d.Store.Read(ctx, c, r.app)
	if err != nil {
		return apix.Output{}, err
	}
	if !ok || !v.Connected {
		return apix.Output{}, refuse(404, "Not connected to "+r.app)
	}
	if v.Fields["access_token"] == "" {
		return apix.Output{}, refuse(401, "No access token for "+r.app)
	}
	if !validDate(r.task.DueDate) {
		return apix.Output{}, refuse(400, "Invalid due_date; expected an ISO 8601 date string")
	}
	provider := d.Providers[r.app]
	if provider == nil {
		return apix.Output{}, refuse(503, "Provider unavailable")
	}
	result, err := provider.Create(ctx, c, v, r.task, c.Operation("create_"+r.app))
	if err != nil {
		return apix.Output{}, err
	}
	if !result.Success && result.Code == "token_refresh_failed" {
		return apix.Output{}, refreshError(r.app)
	}
	if !result.Success && result.Code == "no_access_token" {
		return apix.Output{}, refuse(401, result.Error)
	}
	return body(Document{"success": result.Success, "external_task_id": result.ID, "error": result.Error}), nil
}

func refreshError(app string) *apix.Error {
	return refuse(401, display(app)+" token refresh failed. Please reconnect.")
}

type listing struct{ app, resource, param string }

func (l listing) parse(in apix.Input) (listing, *apix.Error) {
	if l.param != "" {
		l.param = in.Path(l.param)
	}
	return l, nil
}

func (d Dependencies) list(ctx context.Context, c apix.Call, l listing) (apix.Output, error) {
	v, ok, err := d.Store.Read(ctx, c, l.app)
	if err != nil {
		return apix.Output{}, err
	}
	name := display(l.app)
	if !ok {
		return apix.Output{}, refuse(404, name+" integration not found")
	}
	if !v.Connected {
		return apix.Output{}, refreshError(l.app)
	}
	if v.Fields["access_token"] == "" {
		return apix.Output{}, refuse(401, name+" not authenticated")
	}
	p := d.Providers[l.app]
	if p == nil {
		return apix.Output{}, refuse(503, "Provider unavailable")
	}
	return l.pages(ctx, c, p, v)
}

func (l listing) pages(ctx context.Context, c apix.Call, p Provider, v Integration) (apix.Output, error) {
	query := Listing{Resource: l.resource, Parent: l.param}
	seen := map[string]bool{"": true}
	items := []Document{}
	failure := "Failed to fetch " + display(l.app) + " " + l.resource
	for {
		page, err := p.List(ctx, c, v, query, c.Operation(l.resource+":"+l.param+":"+query.Offset))
		if err != nil {
			return apix.Output{}, refuse(500, failure+" due to an internal error")
		}
		if page.Status == 401 {
			return apix.Output{}, refuse(401, display(l.app)+" authentication expired. Please reconnect.")
		}
		if page.Status >= 400 {
			return apix.Output{}, refuse(page.Status, failure)
		}
		items = append(items, page.Items...)
		if !page.More || l.resource != "projects" {
			return body(Document{l.resource: items}), nil
		}
		if seen[page.Offset] {
			return apix.Output{}, refuse(502, "Invalid Asana project pagination cursor")
		}
		seen[page.Offset] = true
		query.Offset = page.Offset
	}
}
