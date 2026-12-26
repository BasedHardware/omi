package taskintegrationsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// ClickUp binds tenant connection reads to the fixed provider origin.
type ClickUp struct {
	Store  *Store
	Client *httpx.Client
}

type directoryRow = taskintegrations.Document

func directoryFailure(code int, msg string) error {
	return &apix.Error{Status: code, Reason: "task_intelligence_store", Detail: msg}
}
func invalidDirectory() error {
	return &apix.Error{Status: 500, Reason: "task_intelligence_store", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

// Directory checks the connection before attempting any provider reads.
func (s ClickUp) Directory(ctx context.Context, c apix.Call, kind, id string) ([]taskintegrations.Document, error) {
	data, err := readTenant(ctx, c, s.Store.docs, func(o tenantReader) (directoryRow, error) { return o.get(integrations, "clickup") })
	if err != nil {
		return nil, err
	}
	if len(data) == 0 {
		return nil, directoryFailure(404, "ClickUp integration not found")
	}
	if !pyvalue.WithBytes(data["connected"]) {
		return nil, directoryFailure(401, "ClickUp token refresh failed. Please reconnect.")
	}
	token := taskintegrations.String(data, "access_token")
	if token == "" {
		return nil, directoryFailure(401, "ClickUp not authenticated")
	}
	query := clickQuery{client: s.Client, token: token, kind: kind}
	switch kind {
	case "teams":
		return query.fetch(ctx, c, "/team", kind)
	case "spaces":
		return query.fetch(ctx, c, httpx.Path("/team", id, "space"), kind)
	default:
		return query.lists(ctx, c, id)
	}
}

type clickQuery struct {
	client      *httpx.Client
	token, kind string
}

func (q clickQuery) failure() error {
	return directoryFailure(500, "Failed to fetch ClickUp "+q.kind+" due to an internal error")
}
func (q clickQuery) fetch(ctx context.Context, c apix.Call, path, key string) ([]directoryRow, error) {
	if q.kind != "teams" {
		path += "?archived=false"
	}
	var raw json.RawMessage
	if err := c.Err(); err != nil {
		return nil, err
	}
	if fault := q.client.Do(ctx, httpx.Request{Method: "GET", Path: "/api/v2" + path, Header: map[string]string{"Authorization": q.token}, Out: &raw}); fault != nil {
		if fault.Status != 0 {
			return nil, directoryFailure(fault.Status, "Failed to fetch ClickUp "+q.kind)
		}
		return nil, q.failure()
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var body map[string]any
	err := decoder.Decode(&body)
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
	lists, err := q.fetch(ctx, c, httpx.Path("/space", space, "list"), "lists")
	if err != nil {
		return nil, err
	}
	folders, err := q.fetch(ctx, c, httpx.Path("/space", space, "folder"), "folders")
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
				return nil, q.failure()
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
		if !pyvalue.WithBytes(r["id"]) {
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
		if !pyvalue.WithBytes(folder["id"]) {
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
		missing[id], err = q.fetch(ctx, c, httpx.Path("/folder", id, "list"), "lists")
		if err != nil {
			return nil, err
		}
	}
	return missing, nil
}
