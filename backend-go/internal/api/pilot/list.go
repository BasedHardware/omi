package pilot

import (
	"encoding/json"
	"strconv"
	"strings"
	"time"
)

// ListRequest is a validated GET /v3/memories request.
type ListRequest struct {
	// Limit is already bounded to 1..500 and Offset to zero or more.
	Limit  int
	Offset int
}

type validationWire struct {
	Type  string `json:"type"`
	Loc   []any  `json:"loc"`
	Msg   string `json:"msg"`
	Input any    `json:"input"`
}

// DecodeList validates the list route's query the way the Python handler does, in its
// order: integer parsing, then device scope, then the cursor rules. query returns every
// value of a parameter.
func DecodeList(query func(name string) []string, device Device) (ListRequest, *Reply) {
	limit, offset := 100, 0
	var invalid []validationWire
	for _, param := range []struct {
		name string
		into *int
	}{{"limit", &limit}, {"offset", &offset}} {
		values := query(param.name)
		if len(values) == 0 {
			continue
		}
		parsed, err := strconv.Atoi(strings.TrimSpace(values[len(values)-1]))
		if err != nil {
			invalid = append(invalid, validationWire{
				Type: "int_parsing", Loc: []any{"query", param.name}, Input: values[len(values)-1],
				Msg: "Input should be a valid integer, unable to parse string as an integer",
			})
			continue
		}
		*param.into = parsed
	}
	if len(invalid) > 0 {
		return ListRequest{}, refuse(422, invalid)
	}
	if reply := checkScope(last(query("device_scope")), last(query("client_device_id")), device); reply != nil {
		return ListRequest{}, reply
	}
	request := ListRequest{Limit: max(1, min(limit, 500)), Offset: max(0, offset)}
	if cursor := strings.TrimSpace(last(query("cursor"))); cursor != "" {
		if request.Offset != 0 {
			return ListRequest{}, refuse(400, "Memory cursor pagination cannot be combined with offset")
		}
		// The recorder's environment holds no cursor secret, so Python can verify no cursor.
		return ListRequest{}, refuse(400, "invalid_or_stale_cursor:malformed_cursor")
	}
	return request, nil
}

func last(values []string) string {
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

// checkScope applies the device-scope rules (backend/utils/client_device.py and
// utils/memory/device_scope_filter.py). The fixture serves scope "all" only.
func checkScope(raw, explicitID string, device Device) *Reply {
	scope := strings.ToLower(strings.TrimSpace(raw))
	if scope == "" {
		scope = "all"
	}
	switch scope {
	case "all":
		return nil
	case "current":
		if device.ClientDeviceID() == "" {
			return refuse(400, "device_scope=current requires X-App-Platform and X-Device-Id-Hash headers")
		}
	case "explicit":
		if explicitID == "" {
			return refuse(400, "device_scope=explicit requires client_device_id query parameter")
		}
	default:
		return refuse(400, "device_scope must be one of: all, current, explicit")
	}
	return outsideFixture("a device-scoped list")
}

// Page returns the rows a request asks for from rows already ordered newest first.
func (r ListRequest) Page(rows []Memory) []Memory {
	if r.Offset >= len(rows) {
		return nil
	}
	rows = rows[r.Offset:]
	if len(rows) > r.Limit {
		rows = rows[:r.Limit]
	}
	return rows
}

// ListReply is the list route's 200: a bare JSON array and the capability headers released
// clients read.
func ListReply(rows []Memory) (*Reply, error) {
	wire := make([]memoryWire, 0, len(rows))
	for _, row := range rows {
		wire = append(wire, historicalWire(row))
	}
	body, err := json.Marshal(wire)
	if err != nil {
		return nil, err
	}
	return &Reply{Status: 200, Body: body, Header: map[string]string{
		"X-Omi-Memory-Device-Scope-Supported":      "true",
		"X-Omi-Memory-Canonical-Lifecycle-Exposed": "true",
		"X-Omi-Memory-Default-Delete-Supported":    "true",
		"Cache-Control":                            "no-store",
	}}, nil
}

// pythonTime formats an instant as Python's datetime.isoformat does for an aware UTC value:
// "+00:00", and six fractional digits only when there is a fraction.
func pythonTime(t time.Time) string {
	t = t.UTC()
	if t.Nanosecond() == 0 {
		return t.Format("2006-01-02T15:04:05+00:00")
	}
	return t.Format("2006-01-02T15:04:05.000000+00:00")
}
