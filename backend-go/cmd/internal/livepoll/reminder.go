package livepoll

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// BindReminders reuses the owner's fenced device list and fresh-token grace period.
func BindReminders(s *convwritestore.Store, project, local string) {
	if project == "" || strings.ContainsAny(project, "/?#") {
		return
	}
	devices := pushdfcm.FirestoreTokens{Docs: s.Docs}
	origin := "https://fcm.googleapis.com"
	token := taskToken
	if local != "" {
		origin = local
		token = func(context.Context) (string, error) { return "local-parity", nil }
	}
	client, err := cloudhttp.New(cloudhttp.Config{HTTP: &http.Client{}, BaseURL: origin, Timeout: 5 * time.Second})
	if err != nil {
		return
	}
	req := cloudhttp.Request{Path: "/v1/projects/" + project + "/messages:send", Token: token, Limit: 65536}
	s.Reminder = func(ctx context.Context, c apix.Call, id string, data map[string]any) {
		uid := c.Tenant()
		tokens, e := devices.Tokens(ctx, uid)
		if e != nil || len(tokens) > 500 {
			return
		}
		refused := map[string]string{}
		for _, device := range tokens {
			if c.Err() != nil {
				return
			}
			message := backgroundReminder(uid, id, device, data)
			raw, sendErr := client.JSON(ctx, req, map[string]any{"message": message}, 65536)
			if code := permanent(raw); sendErr != nil && code != "" {
				refused[device] = code
			}
		}
		if len(refused) == 0 {
			return
		}
		if e = devices.Remove(ctx, uid, refused, s.Clock.Now().Add(-10*time.Minute)); e != nil {
			slog.WarnContext(ctx, "reminder token cleanup unavailable")
		}
	}
}

func permanent(raw []byte) string {
	var response struct {
		Error struct {
			Status  string `json:"status"`
			Details []struct {
				ErrorCode string `json:"errorCode"`
			} `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &response) != nil {
		return ""
	}
	for _, detail := range response.Error.Details {
		switch detail.ErrorCode {
		case "UNREGISTERED", "INVALID_REGISTRATION_TOKEN":
			return detail.ErrorCode
		case "":
			continue
		default:
			return ""
		}
	}
	if response.Error.Status == "NOT_FOUND" {
		return response.Error.Status
	}
	return ""
}

func backgroundReminder(uid, id, token string, data map[string]any) map[string]any {
	// Legacy mobile clients collapse a reminder by the first 16 hex digits.
	sum := md5sum([]byte(fmt.Sprintf("%s:%s:%s", uid, data["type"], id)))
	tag := fmt.Sprintf("%x", sum[:8])
	return map[string]any{
		"token": token, "data": data,
		"android": map[string]any{"collapse_key": tag, "priority": "high"},
		"apns":    map[string]any{"headers": map[string]string{"apns-collapse-id": tag, "apns-push-type": "background", "apns-priority": "5", "apns-topic": "com.friend-app-with-wearable.ios12"}, "payload": map[string]any{"aps": map[string]int{"content-available": 1}}},
		"webpush": map[string]any{"headers": map[string]string{"Topic": tag, "Urgency": "high"}, "notification": map[string]string{"icon": "/logo.png"}},
	}
}
