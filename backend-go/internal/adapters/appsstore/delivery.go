package appsstore

import (
	"context"
	"crypto"
	"encoding/hex"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Delivery sends the same platform-specific envelope as utils.notifications.
type Delivery struct {
	Tokens interface {
		Tokens(context.Context, string) ([]string, error)
		Remove(context.Context, string, map[string]string, time.Time) error
	}
	PlainText func(string) string
	Client    *cloudhttp.Client
	Token     cloudhttp.Token
	Project   string
	Clock     clock.Clock
}

func notificationTag(uid, title, body string, data map[string]string) (string, error) {
	// The first 16 hex digits identify duplicate messages across Python and Go.
	if !crypto.MD5.Available() {
		return "", errors.New("notification tag digest unavailable")
	}
	h := crypto.MD5.New()
	suffix := data["app_id"]
	if suffix == "" {
		suffix = data["type"]
	}
	if _, err := h.Write([]byte(uid + ":" + title + ":" + body + ":" + suffix)); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil))[:16], nil
}

func deviceEnvelope(token, tag, title, body string, data map[string]string) map[string]any {
	return map[string]any{"message": map[string]any{
		"token": token, "notification": map[string]string{"title": title, "body": body}, "data": data,
		"android": map[string]any{"collapse_key": tag, "priority": "normal", "notification": map[string]string{"tag": tag}},
		"apns":    map[string]any{"headers": map[string]string{"apns-collapse-id": tag}},
		"webpush": map[string]any{"headers": map[string]string{"Topic": tag, "Urgency": "high"}, "notification": map[string]string{"title": title, "body": body, "icon": "/logo.png"}},
	}}
}

// Deliver reads device and legacy tokens under the recipient's deletion fence.
func (d Delivery) Deliver(ctx context.Context, c apix.Call, uid, title, body string, data map[string]string) {
	if err := d.send(ctx, c, uid, title, body, data); err != nil {
		slog.WarnContext(ctx, "app notification delivery failed")
	}
}

func (d Delivery) send(ctx context.Context, c apix.Call, uid, title, body string, data map[string]string) error {
	if err := c.Err(); err != nil {
		return err
	}
	tokens, err := d.Tokens.Tokens(ctx, uid)
	if err != nil || len(tokens) == 0 {
		return err
	}
	if len(tokens) > 500 || d.Client == nil || d.Token == nil || d.Project == "" || strings.ContainsAny(d.Project, "/%.?#") {
		return errors.New("notification delivery unavailable")
	}
	body = d.PlainText(body)
	tag, err := notificationTag(uid, title, body, data)
	if err != nil {
		return err
	}
	var failed error
	invalid := map[string]string{}
	for _, token := range tokens {
		req := cloudhttp.Request{Token: d.Token, Path: "/v1/projects/" + d.Project + "/messages:send", Limit: 65536}
		raw, sendErr := d.Client.JSON(ctx, req, deviceEnvelope(token, tag, title, body, data), 65536)
		if sendErr != nil {
			failed = sendErr
			if code := rejectedToken(raw); code != "" {
				invalid[token] = code
			}
		}
	}
	if len(invalid) > 0 {
		return errors.Join(failed, d.Tokens.Remove(ctx, uid, invalid, d.Clock.Now().Add(-10*time.Minute)))
	}
	return failed
}

func rejectedToken(raw []byte) string {
	var response struct {
		Error struct {
			Details []struct {
				Code string `json:"errorCode"`
			} `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &response) != nil {
		return ""
	}
	for _, item := range response.Error.Details {
		switch item.Code {
		case "UNREGISTERED", "INVALID_REGISTRATION_TOKEN", "NOT_FOUND":
			return item.Code
		}
	}
	return ""
}
