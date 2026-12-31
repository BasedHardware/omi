package edgestore

import (
	"context"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

// ExperimentEvents sends only the server-assigned exposure, with a stable retry ID.
type ExperimentEvents struct {
	Client                        *httpx.Client
	Token, Stage, Internal, Tests string
}

func rosterHas(raw, uid string) bool {
	for id := range strings.SplitSeq(raw, ",") {
		if strings.TrimSpace(id) == uid {
			return true
		}
	}
	return false
}

// Capture timestamps retries with the original assignment time.
func (e ExperimentEvents) Capture(ctx context.Context, uid, key string, record map[string]any) bool {
	id := uuid.NewSHA1(uuid.NameSpaceURL, []byte(key+"/"+uid)).String()
	arm := record["arm"]
	platform, valid := record["platform"].(string)
	if !valid {
		platform = "unknown"
	}
	if p, ok := record["platform"].(*string); ok && p != nil {
		platform = *p
	}
	platform = strings.ToLower(strings.TrimSpace(platform))
	switch platform {
	case "ios", "android", "macos", "windows", "web", "mcp", "server":
	default:
		platform = "unknown"
	}
	props := map[string]any{
		"$feature_flag": key, "$feature_flag_response": arm, "$feature/" + key: arm, "assignment": "server",
		"$insert_id": id, "source_platform": platform, "emitter": "server", "environment": e.Stage,
		"test": uid == "omi-release-probe" || strings.HasPrefix(uid, "cfc_") || rosterHas(e.Tests, uid),
	}
	if rosterHas(e.Internal, uid) {
		props["internal"] = true
	}
	if build := record["build"]; build != nil && build != (*int64)(nil) {
		props["app_build"] = build
	}
	body := map[string]any{"api_key": e.Token, "uuid": id, "event": "$feature_flag_called", "distinct_id": uid, "properties": props}
	if at, ok := record["assigned_at"].(time.Time); ok {
		body["timestamp"] = at.UTC()
	}
	return e.Client.Do(ctx, httpx.Request{Method: "POST", Path: "/capture/", Body: body}) == nil
}
