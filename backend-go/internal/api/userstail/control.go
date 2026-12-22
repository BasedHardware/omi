package userstail

import (
	"context"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func build(raw string) int {
	n, err := strconv.Atoi(strings.TrimSpace(raw[strings.LastIndexByte(raw, '+')+1:]))
	if err != nil {
		return -1
	}
	return n
}

func minimums(floors map[string]int, in input) ([]object, bool) {
	client := build(in.Header("X-App-Build"))
	if client < 0 {
		client = build(in.Header("X-App-Version"))
	}
	platforms := []string{"android", "ios", "linux", "macos", "web", "windows"}
	var builds []object
	upgrade := false
	for _, k := range platforms {
		floor := max(0, floors[k])
		builds = append(builds, object{"platform": k, "minimum_supported_build": floor})
		if strings.EqualFold(strings.TrimSpace(in.Header("X-App-Platform")), k) && floor > 0 && client < floor {
			upgrade = true
		}
	}
	return builds, upgrade
}

func validField(k string, v any) bool {
	switch k {
	case "schema_version":
		return v == int64(1)
	case "data_plane":
		return v == nil || v == "legacy" || v == "cell"
	case "state":
		return slices.Contains([]any{"legacy", "migrated", "migrating", "new", "rolled_back_stranded"}, v)
	case "checkpoint_phase":
		return slices.Contains([]any{"not_started", "inventory", "offline_queue_fenced", "exporting", "importing", "verifying", "cutover_ready", "completed", "failed", "paused"}, v)
	case "offline_queue_instruction":
		return v == "none" || v == "drain" || v == "quarantine"
	case "account_generation", "ui_generation", "api_generation":
		n, ok := v.(int64)
		return ok && n >= 0
	case "stranded_new_data", "destination_backend_bound":
		_, ok := v.(bool)
		return ok
	case "checkpoint_token":
		s, ok := v.(string)
		return v == nil || ok && utf8.RuneCountInString(s) <= 128
	case "manifest_id":
		s, ok := v.(string)
		match, err := regexp.MatchString("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$", s)
		return v == nil || ok && err == nil && match
	case "uid":
		return true
	}
	return false
}

func (p Ports) control(ctx context.Context, c call, in input) (output, error) {
	return cutover(ctx, c, in, p.Data, p.Floors)
}

// ControlReader returns the owner's raw cutover document, or nil when it is absent.
type ControlReader interface {
	Control(context.Context, apix.Call) (object, error)
}

func cutover(ctx context.Context, c call, in input, read ControlReader, floors map[string]int) (output, error) {
	d, err := read.Control(ctx, c)
	if err != nil {
		return output{}, err
	}
	bad := Refuse(503, object{"code": "account_cutover_state_unavailable", "retryable": true})
	if d != nil && d["uid"] != c.Tenant() {
		return output{}, bad
	}
	v := object{"state": "legacy", "account_generation": 0, "ui_generation": 0, "api_generation": 0, "offline_queue_instruction": "none", "stranded_new_data": false, "checkpoint_phase": "not_started", "destination_backend_bound": false}
	for k, x := range d {
		if !validField(k, x) {
			return output{}, bad
		}
		v[k] = x
	}
	builds, upgrade := minimums(floors, in)
	action := "none"
	switch v["state"] {
	case "legacy":
		v["ui_generation"], v["api_generation"] = 0, 0
	case "migrated":
		v["state"] = "legacy"
	case "migrating", "new":
		action = "migration_maintenance"
		v["offline_queue_instruction"] = "quarantine"
	case "rolled_back_stranded":
		v["offline_queue_instruction"] = "quarantine"
	}
	if upgrade {
		action = "force_upgrade"
	}
	manifest := object{"schema_version": 1}
	for _, k := range []string{"manifest_id", "checkpoint_phase", "checkpoint_token", "destination_backend_bound", "stranded_new_data"} {
		manifest[k] = v[k]
	}
	return output{Body: object{"schema_version": 1, "state": v["state"], "account_generation": v["account_generation"], "ui_generation": v["ui_generation"], "api_generation": v["api_generation"], "client_action": action, "offline_queue_instruction": v["offline_queue_instruction"], "stranded_new_data": v["stranded_new_data"], "legacy_writes_allowed": action == "none", "product_traffic_allowed": action == "none", "auth_bootstrap_reachable": true, "minimum_supported_builds": builds, "migration": manifest}}, nil
}
