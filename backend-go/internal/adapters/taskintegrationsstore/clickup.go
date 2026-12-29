package taskintegrationsstore

import (
	"context"
	"fmt"
	"net/http"
	"net/url"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type directoryRow = taskintegrations.Document

func directoryFailure(code int, msg string) error {
	return &apix.Error{Status: code, Reason: "task_intelligence_store", Detail: msg}
}

func invalidDirectory() error {
	return &apix.Error{Status: 500, Reason: "task_intelligence_store", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func (s Providers) clickup(ctx context.Context, c apix.Call, data directoryRow, kind, id string) ([]directoryRow, error) {
	token, ok := data["access_token"].(string)
	if !ok {
		return nil, directoryFailure(500, "Failed to fetch ClickUp "+kind+" due to an internal error")
	}
	query := clickQuery{provider: s, data: data, token: token, kind: kind}
	switch kind {
	case "teams":
		return query.fetch(ctx, c, "/team", kind)
	case "spaces":
		return query.fetch(ctx, c, "/team/"+url.PathEscape(id)+"/space", kind)
	default:
		return query.lists(ctx, c, id)
	}
}

type clickQuery struct {
	provider    Providers
	data        directoryRow
	token, kind string
}

func (q clickQuery) failure() error {
	return directoryFailure(500, "Failed to fetch ClickUp "+q.kind+" due to an internal error")
}

func (q clickQuery) fetch(ctx context.Context, c apix.Call, path, key string) ([]directoryRow, error) {
	if q.kind != "teams" {
		path += "?archived=false"
	}
	code, body, err := oauth.Do(ctx, c, q.provider.Client, http.MethodGet, "https://api.clickup.com/api/v2"+path, q.token, "", nil)
	if code == 401 {
		if _, e := q.provider.save(ctx, c, "clickup", q.data, directoryRow{"connected": false}); e != nil {
			return nil, e
		}
	}
	if code != 0 && code != 200 {
		return nil, directoryFailure(code, "Failed to fetch ClickUp "+q.kind)
	}
	if code == 0 {
		return nil, q.failure()
	}
	return q.decode(body, key, err)
}

func (q clickQuery) decode(body directoryRow, key string, err error) ([]directoryRow, error) {
	value, exists := body[key]
	if (err != nil || body == nil) && q.kind != "lists" {
		return nil, q.failure()
	}
	if !exists && q.kind != "lists" {
		return []directoryRow{}, nil
	}
	items, ok := value.([]any)
	if !ok {
		if q.kind == "lists" {
			return nil, directoryFailure(502, "Invalid ClickUp response")
		}
		return nil, invalidDirectory()
	}
	rows := make([]directoryRow, len(items))
	for i, item := range items {
		row, valid := item.(directoryRow)
		if !valid {
			if key == "lists" {
				// Python fetches the folders before validating individual lists.
				continue
			}
			if q.kind == "lists" {
				return nil, q.failure()
			}
			return nil, invalidDirectory()
		}
		rows[i] = row
	}
	return rows, nil
}

func (q clickQuery) lists(ctx context.Context, c apix.Call, space string) ([]directoryRow, error) {
	lists, err := q.fetch(ctx, c, "/space/"+url.PathEscape(space)+"/list", "lists")
	if err != nil {
		return nil, err
	}
	folders, err := q.fetch(ctx, c, "/space/"+url.PathEscape(space)+"/folder", "folders")
	if err != nil {
		return nil, err
	}
	missing, err := q.fallback(ctx, c, folders)
	if err != nil {
		return nil, err
	}
	for _, folder := range folders {
		rows, ok := folder["lists"].([]any)
		if !ok {
			lists = append(lists, missing[fmt.Sprint(folder["id"])]...)
			continue
		}
		for _, item := range rows {
			row, valid := item.(directoryRow)
			if !valid {
				row = nil
			}
			lists = append(lists, row)
		}
	}
	return uniqueLists(lists)
}

func uniqueLists(rows []directoryRow) ([]directoryRow, error) {
	seen := make(map[string]bool)
	result := rows[:0]
	for _, r := range rows {
		if r == nil {
			return nil, directoryFailure(500, "Failed to fetch ClickUp lists due to an internal error")
		}
		if !pyvalue.WithNumber(r["id"]) {
			return nil, directoryFailure(502, "Missing ClickUp list ID")
		}
		id := fmt.Sprint(r["id"])
		if !seen[id] {
			seen[id] = true
			result = append(result, r)
		}
	}
	return result, nil
}

// Only distinct folders without embedded lists count toward the ten-call limit.
func (q clickQuery) fallback(ctx context.Context, c apix.Call, folders []directoryRow) (map[string][]directoryRow, error) {
	missing := map[string][]directoryRow{}
	var order []string
	for _, folder := range folders {
		if _, ok := folder["lists"].([]any); ok {
			continue
		}
		if !pyvalue.WithNumber(folder["id"]) {
			return nil, directoryFailure(502, "Missing ClickUp folder ID")
		}
		id := fmt.Sprint(folder["id"])
		if _, seen := missing[id]; !seen {
			missing[id] = nil
			order = append(order, id)
		}
	}
	if len(order) > 10 {
		return nil, directoryFailure(502, "Too many ClickUp folders missing lists")
	}
	for _, id := range order {
		var err error
		missing[id], err = q.fetch(ctx, c, "/folder/"+url.PathEscape(id)+"/list", "lists")
		if err != nil {
			return nil, err
		}
	}
	return missing, nil
}
