package screenframes

import (
	"cmp"
	"maps"
	"slices"
)

type summaryResult struct {
	Apps     map[string]*appSummary `json:"apps"`
	Total    int                    `json:"total_screenshots"`
	Coverage coverage               `json:"coverage"`
}

type appSummary struct {
	Count  int      `json:"count"`
	First  any      `json:"first_seen"`
	Last   any      `json:"last_seen"`
	Titles []string `json:"window_titles"`
}

type coverage struct {
	Source    string           `json:"source"`
	Limit     int              `json:"row_limit"`
	Truncated bool             `json:"truncated"`
	First     any              `json:"first_observed_at"`
	Last      any              `json:"last_observed_at"`
	Complete  string           `json:"capture_completeness"`
	Devices   []deviceCoverage `json:"devices"`
}

type deviceCoverage struct {
	ID            string  `json:"device_id"`
	First         string  `json:"first_observed_at"`
	Last          string  `json:"last_observed_at"`
	SyncedThrough *string `json:"synced_through"`
}

func stringField(row ActivityRow, key string) string {
	v, ok := row[key].(string)
	if !ok {
		return ""
	}
	return v
}

func summarize(rows []ActivityRow) summaryResult {
	truncated := len(rows) > summaryLimit
	rows = rows[:min(len(rows), summaryLimit)]
	c := coverage{Source: "synced_screen_activity", Limit: summaryLimit, Truncated: truncated, Complete: "unknown"}
	if len(rows) != 0 {
		c.First, c.Last = rows[0]["timestamp"], rows[len(rows)-1]["timestamp"]
	}
	c.Devices = observedDevices(rows)
	return summaryResult{Apps: summarizeApps(rows), Total: len(rows), Coverage: c}
}

func summarizeApps(rows []ActivityRow) map[string]*appSummary {
	apps := make(map[string]*appSummary)
	titles := make(map[string]map[string]struct{})
	for _, row := range rows {
		name := cmp.Or(stringField(row, "appName"), "Unknown")
		app := apps[name]
		if app == nil {
			app = &appSummary{First: row["timestamp"]}
			apps[name] = app
			titles[name] = make(map[string]struct{})
		}
		app.Count++
		app.Last = row["timestamp"]
		if title := stringField(row, "windowTitle"); title != "" {
			titles[name][title] = struct{}{}
		}
	}
	for name, app := range apps {
		keys := slices.Sorted(maps.Keys(titles[name]))
		app.Titles = append([]string{}, keys[:min(10, len(keys))]...)
	}
	return apps
}

func observedDevices(rows []ActivityRow) []deviceCoverage {
	type bounds struct {
		first, last string
		coverage    deviceCoverage
	}
	devices := make(map[string]bounds)
	for _, row := range rows {
		stamp := stringField(row, "timestamp")
		key, ok := normalizeTimestamp(stamp)
		if !ok {
			continue
		}
		id := cmp.Or(stringField(row, "clientDeviceId"), stringField(row, "deviceName"), "unknown")
		current, exists := devices[id]
		if !exists {
			current = bounds{key, key, deviceCoverage{ID: id, First: stamp, Last: stamp}}
		}
		if key < current.first {
			current.first, current.coverage.First = key, stamp
		}
		if key > current.last {
			current.last, current.coverage.Last = key, stamp
		}
		devices[id] = current
	}
	result := make([]deviceCoverage, 0, len(devices))
	for _, id := range slices.Sorted(maps.Keys(devices)) {
		result = append(result, devices[id].coverage)
	}
	return result
}
