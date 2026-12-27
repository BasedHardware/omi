package taskintegrationsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func providerName(key string) string {
	return map[string]string{"asana": "Asana", "google_tasks": "Google Tasks", "todoist": "Todoist", "clickup": "ClickUp"}[key]
}

func failedCreate(reason string) directoryRow {
	return directoryRow{"success": false, "error": reason, "external_task_id": nil}
}

// ISO week 1 contains January 4. A missing weekday means Monday.
func weekDate(raw string) string {
	year, err := strconv.Atoi(raw[:4])
	if err != nil || year <= 0 {
		return ""
	}
	sep := ""
	if raw[4] == '-' {
		sep = "-"
	}
	end := 7 + len(sep)
	if len(raw) < end {
		return ""
	}
	week, err := strconv.Atoi(raw[end-2 : end])
	if err != nil || week < 1 || week > 53 {
		return ""
	}
	day := 1
	if len(raw) > end+len(sep) && strings.HasPrefix(raw[end:], sep) {
		digit := raw[end+len(sep)]
		if digit >= '0' && digit <= '9' {
			day = int(digit - '0')
			if day < 1 || day > 7 {
				return ""
			}
			end += len(sep) + 1
		}
	}
	jan4 := time.Date(year, time.January, 4, 0, 0, 0, 0, time.UTC)
	date := jan4.AddDate(0, 0, 7*(week-1)+day-1-(int(jan4.Weekday())+6)%7)
	if y, w := date.ISOWeek(); y != year || w != week || date.Year() > 9999 {
		return ""
	}
	return date.Format(time.DateOnly) + raw[end:]
}

func parseTaskDate(raw string) (time.Time, bool, bool) {
	if len(raw) >= 7 && (raw[4] == 'W' || raw[4:6] == "-W") {
		raw = weekDate(raw)
	}
	if len(raw) < 8 || strings.HasPrefix(raw, "0000") {
		return time.Time{}, false, false
	}
	date := time.DateOnly
	if raw[4] != '-' {
		date = "20060102"
	}
	if len(raw) <= len(date) {
		at, err := time.Parse(date, raw)
		return at, false, err == nil
	}
	_, width := utf8.DecodeRuneInString(raw[len(date):])
	clock := raw[len(date)+width:]
	raw = raw[:len(date)] + "T" + clock
	zone := ""
	if i := strings.IndexAny(clock, "Z+-"); i >= 0 {
		switch len(clock) - i {
		case 1, 6:
			zone = "Z07:00"
		case 3:
			zone = "-07"
		case 5:
			zone = "-0700"
		default:
			return time.Time{}, false, false
		}
		clock = clock[:i]
	}
	if i := strings.IndexAny(clock, ".,"); i >= 0 {
		// fromisoformat treats a fraction after hours or minutes as fractional seconds.
		switch i {
		case 2:
			raw = raw[:len(date)+1+i] + ":00:00" + raw[len(date)+1+i:]
			clock = clock[:i] + ":00:00"
		case 4:
			raw = raw[:len(date)+1+i] + "00" + raw[len(date)+1+i:]
			clock = clock[:i] + "00"
		case 5:
			raw = raw[:len(date)+1+i] + ":00" + raw[len(date)+1+i:]
			clock = clock[:i] + ":00"
		default:
			clock = clock[:i]
		}
	}
	layout := map[int]string{2: "15", 4: "1504", 5: "15:04", 6: "150405", 8: "15:04:05"}[len(clock)]
	if layout == "" {
		return time.Time{}, false, false
	}
	at, err := time.Parse(date+"T"+layout+zone, raw)
	_, off := at.Zone()
	return at, zone != "", err == nil && off > -86400 && off < 86400
}

func (s Providers) prepare(ctx context.Context, c apix.Call, key string, data directoryRow) error {
	if key != "asana" && key != "google_tasks" {
		return nil
	}
	if _, ok := data["expires_at"].(string); !ok && pyvalue.WithBytes(data["expires_at"]) {
		return invalidDirectory()
	}
	if key == "google_tasks" && !pyvalue.WithBytes(data["expires_at"]) {
		return s.refresh(ctx, c, key, data)
	}
	if !s.needsRefresh(data) {
		return nil
	}
	if pyvalue.WithBytes(data["refresh_token"]) {
		return s.refresh(ctx, c, key, data)
	}
	return s.update(ctx, c, key, data, directoryRow{"connected": false})
}

// CreateExternal validates the connection before the optional due date, as in FastAPI.
func (s Providers) CreateExternal(ctx context.Context, c apix.Call, key string, input taskintegrations.Document) (taskintegrations.Document, error) {
	data, err := s.connection(ctx, c, key)
	if err != nil {
		return nil, err
	}
	if !pyvalue.WithBytes(data["connected"]) {
		return nil, directoryFailure(404, "Not connected to "+key)
	}
	if !pyvalue.WithBytes(data["access_token"]) {
		return nil, directoryFailure(401, "No access token for "+key)
	}
	raw := taskintegrations.String(input, "due_date")
	due, aware, valid := parseTaskDate(raw)
	if raw != "" && !valid {
		return nil, directoryFailure(400, "Invalid due_date; expected an ISO 8601 date string")
	}
	if err = s.prepare(ctx, c, key, data); err != nil {
		return nil, err
	}
	if data["connected"] == false {
		return nil, expiredConnection(key)
	}
	if !pyvalue.WithBytes(data["access_token"]) {
		return nil, directoryFailure(401, "No access token for "+key)
	}
	if aware && key != "clickup" {
		// The fenced connection authorizes the call. Only its calendar date
		// needs the user's display timezone.
		var owner directoryRow
		_, e := s.Store.docs.ReadTenantRoot(ctx, c, []string{"time_zone"}, &owner)
		if e != nil {
			// Python returns an application-level failure on a timezone lookup error.
			return createResponse(key, 0, nil, false)
		}
		zone, zoneErr := time.LoadLocation(taskintegrations.String(owner, "time_zone"))
		if zoneErr != nil {
			zone = time.UTC
		}
		due = due.In(zone)
	}
	target, body, reason := externalTask(key, data, input, due)
	if reason != "" {
		return failedCreate(reason), nil
	}
	return s.create(ctx, c, key, data, target, body)
}

func expiredConnection(key string) error {
	return directoryFailure(401, providerName(key)+" token refresh failed. Please reconnect.")
}

func externalTask(key string, data, input directoryRow, due time.Time) (string, directoryRow, string) {
	title := input["title"]
	payload := directoryRow{}
	description := func(field string) {
		if pyvalue.WithBytes(input["description"]) {
			payload[field] = input["description"]
		}
	}
	date := func(field, suffix string) {
		if pyvalue.WithBytes(input["due_date"]) {
			payload[field] = due.Format(time.DateOnly) + suffix
		}
	}
	switch key {
	case "todoist":
		payload["content"], payload["priority"] = title, 2
		description("description")
		date("due_string", "")
		return "https://api.todoist.com/api/v1/tasks", payload, ""
	case "asana":
		if !pyvalue.WithBytes(data["workspace_gid"]) {
			return "", nil, "No workspace configured"
		}
		payload["name"], payload["workspace"] = title, data["workspace_gid"]
		description("notes")
		date("due_on", "")
		if pyvalue.WithBytes(data["user_gid"]) {
			payload["assignee"] = data["user_gid"]
		}
		if pyvalue.WithBytes(data["project_gid"]) {
			payload["projects"] = []any{data["project_gid"]}
		}
		return "https://app.asana.com/api/1.0/tasks", directoryRow{"data": payload}, ""
	case "google_tasks":
		list := taskintegrations.String(data, "default_list_id")
		if list == "" {
			return "", nil, "No task list configured"
		}
		payload["title"] = title
		description("notes")
		date("due", "T00:00:00.000Z")
		return "https://tasks.googleapis.com/tasks/v1/lists/" + url.PathEscape(list) + "/tasks", payload, ""
	case "clickup":
		list := taskintegrations.String(data, "list_id")
		if list == "" {
			return "", nil, "No list configured"
		}
		payload["name"] = title
		description("description")
		if pyvalue.WithBytes(input["due_date"]) {
			payload["due_date"] = int64((float64(due.Unix()) + float64(due.Nanosecond()/1000)/1e6) * 1000)
		}
		return "https://api.clickup.com/api/v2/list/" + url.PathEscape(list) + "/task", payload, ""
	default:
		return "", nil, "Unsupported integration: " + key
	}
}

func (s Providers) create(ctx context.Context, c apix.Call, key string, data directoryRow, target string, body directoryRow) (directoryRow, error) {
	payload, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	code, result, err := s.postTask(ctx, c, key, data, target, payload)
	if code == 401 && (key == "asana" || key == "google_tasks") {
		if e := s.refresh(ctx, c, key, data); e != nil {
			return nil, expiredConnection(key)
		}
		code, result, err = s.postTask(ctx, c, key, data, target, payload)
	}
	if code == 401 {
		if _, e := s.save(ctx, c, key, data, directoryRow{"connected": false}); e != nil {
			return nil, e
		}
	}
	return createResponse(key, code, result, err == nil)
}

func createResponse(key string, code int, result directoryRow, decoded bool) (directoryRow, error) {
	if code != 0 && code != 200 && code != 201 {
		return failedCreate(providerName(key) + " API error: " + strconv.Itoa(code)), nil
	}
	if !decoded || result == nil {
		return failedCreate("Failed to create task due to an internal error"), nil
	}
	id := result["id"]
	switch key {
	case "asana":
		nested, valid := result["data"].(directoryRow)
		if _, exists := result["data"]; !valid && exists {
			return failedCreate("Failed to create task due to an internal error"), nil
		}
		id = nested["gid"]
	case "todoist":
		if id == nil {
			id = "None"
		} else {
			id = fmt.Sprint(id)
		}
	}
	if _, ok := id.(string); !ok && id != nil {
		return nil, invalidDirectory()
	}
	return directoryRow{"success": true, "error": nil, "external_task_id": id}, nil
}

func (s Providers) postTask(ctx context.Context, c apix.Call, key string, data directoryRow, target string, payload []byte) (int, directoryRow, error) {
	token := taskintegrations.String(data, "access_token")
	if key != "clickup" {
		token = "Bearer " + token
	}
	return oauth.Do(ctx, c, s.Client, http.MethodPost, target, token, "application/json", bytes.NewReader(payload))
}
