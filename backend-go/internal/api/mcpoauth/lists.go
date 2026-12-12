package mcpoauth

import (
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func integrationBounds(args object) *apix.Error {
	for _, spec := range []struct {
		name               string
		fallback, min, max int
	}{{"limit", 100, 1, 1000}, {"offset", 0, 0, 1<<31 - 1}, {"max_transcript_segments", 100, -1, 1000}} {
		n := spec.fallback
		if raw, ok := args[spec.name].(string); ok {
			value, err := strconv.Atoi(raw)
			if err != nil {
				return badNumber(spec.name, raw, "int_parsing")
			}
			n = value
		}
		if n < spec.min {
			return badNumber(spec.name, args[spec.name], "greater_than_equal")
		}
		if n > spec.max {
			return badNumber(spec.name, args[spec.name], "less_than_equal")
		}
		args[spec.name] = n
	}
	return nil
}
func badNumber(k string, v any, kind string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: kind, Loc: []any{"query", k}, Input: v, Msg: "Invalid integer"})
}
func listArgs(name string, in apix.Input, args object) (object, *apix.Error) {
	limit, upper := 100, 1000
	switch name {
	case "get_memories":
		limit, upper = 25, 500
		if _, ok := args["sort"]; !ok {
			args["sort"] = "created_desc"
		}
		if !slices.Contains([]string{"scoring_desc", "created_desc", "updated_desc", "manual_first"}, str(args, "sort")) {
			return nil, problem(400, "Invalid sort. Expected one of: scoring_desc, created_desc, updated_desc, manual_first.")
		}
	case "get_deleted_conversations":
		upper = 500
	case "search_memories", "search_conversations":
		if len(in.Query("query")) == 0 {
			return nil, missing("query", "query")
		}
		limit = 10
	}
	if bad := parseFlags(args, in); bad != nil {
		return nil, bad
	}
	if args["include_transcript"] == true {
		upper = 100
	}
	if bad := syncFilter(args, name); bad != nil {
		return nil, bad
	}
	return pageBounds(name, in, args, limit, upper)
}
func pageBounds(name string, in apix.Input, args object, limit, upper int) (object, *apix.Error) {
	for _, k := range []string{"limit", "offset"} {
		if _, ok := args[k]; ok {
			n, issues := apix.QueryInt(in, k)
			if len(issues) > 0 {
				return nil, apix.Invalid(issues...)
			}
			if k == "offset" {
				args[k] = max(0, min(n, 100000))
			} else {
				limit = n
			}
		}
	}
	if name == "get_deleted_conversations" && (limit < 1 || limit > 500) {
		return nil, badNumber("limit", limit, "value_error")
	}
	args["limit"] = max(1, min(limit, upper))
	return args, nil
}
func parseFlags(args object, in apix.Input) *apix.Error {
	for _, k := range []string{"reviewed", "manually_added", "include_activity", "include_sensitive", "include_transcript"} {
		if _, ok := args[k]; ok {
			v, issues := apix.QueryBool(in, k)
			if len(issues) > 0 {
				return apix.Invalid(issues...)
			}
			args[k] = v
		}
	}
	return nil
}
func syncFilter(args object, name string) *apix.Error {
	key := "updated_since"
	if name == "get_deleted_conversations" {
		key = "deleted_since"
	}
	v, ok := args[key].(string)
	if !ok || strings.HasPrefix(name, "search_") {
		return nil
	}
	if strings.TrimSpace(v) == "" {
		return problem(400, "Invalid "+key+" format: empty value. Expected ISO 8601 with a timezone offset.")
	}
	if _, err := time.Parse(time.RFC3339Nano, v); err != nil {
		suffix := "."
		if _, e := time.Parse("2006-01-02T15:04:05", v); e == nil || len(v) == 10 {
			suffix = " with an explicit timezone offset."
		}
		return problem(400, "Invalid "+key+" format: '"+v+"'. Expected ISO 8601"+suffix)
	}
	if key == "deleted_since" {
		return nil
	}
	alternative := "page this endpoint without updated_since using sort, offset/limit, or the X-Next-Cursor cursor"
	if name == "get_conversations" {
		alternative = "page this endpoint with the opaque X-Next-Cursor cursor (created_at DESC, id keyset); deletions are served by GET /v1/mcp/conversations/deleted?deleted_since="
	}
	return problem(400, "incremental_sync_unsupported: "+strings.TrimPrefix(name, "get_")+" do not persist a queryable updated_at revision field, so updated_since cannot be served truthfully. Supported alternative: "+alternative+".")
}
