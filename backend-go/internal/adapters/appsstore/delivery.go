package appsstore

import (
	"context"
	"crypto"
	"encoding/hex"
	"encoding/json"
	"errors"
	"log/slog"
	"maps"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Delivery sends the same platform-specific envelope as utils.notifications.
type Delivery struct {
	Docs      *docstore.Store
	Tokens    func(context.Context, string) ([]string, error)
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
	suffix := data["type"]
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
func (d Delivery) Deliver(ctx context.Context, c apix.Call, title, body string, data map[string]string) {
	if err := d.send(ctx, c, title, body, data); err != nil {
		slog.WarnContext(ctx, "app notification delivery failed")
	}
}

func (d Delivery) send(ctx context.Context, c apix.Call, title, body string, data map[string]string) error {
	if err := c.Err(); err != nil {
		return err
	}
	uid := c.Tenant()
	tokens, err := d.Tokens(ctx, uid)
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
		raw, sendErr := d.postDevice(ctx, c, deviceEnvelope(token, tag, title, body, data))
		if sendErr != nil {
			if err := c.Err(); err != nil {
				return err
			}
			failed = sendErr
			if code := rejectedToken(raw, sendErr); code != "" {
				invalid[token] = code
			}
		}
	}
	if len(invalid) > 0 {
		return errors.Join(failed, d.remove(ctx, c, invalid))
	}
	return failed
}

// firebase_admin retries 500 and 503 four times for the same device. Keep
// the envelope and the hourly reservation unchanged across attempts.
func (d Delivery) postDevice(ctx context.Context, c apix.Call, payload map[string]any) ([]byte, error) {
	req := cloudhttp.Request{Token: d.Token, Path: "/v1/projects/" + d.Project + "/messages:send", Limit: 65536}
	for attempt := 0; ; attempt++ {
		if attempt > 1 {
			select {
			case <-d.Clock.After(time.Second << (attempt - 2)):
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		}
		if err := c.Err(); err != nil {
			return nil, err
		}
		raw, err := d.Client.JSON(ctx, req, payload, 65536)
		retry := cloudhttp.Status(err, http.StatusInternalServerError) || cloudhttp.Status(err, http.StatusServiceUnavailable)
		if !retry || attempt == 4 {
			return raw, err
		}
	}
}

func rejectedToken(raw []byte, err error) string {
	var response struct {
		Error struct {
			Status  string `json:"status"`
			Details []struct {
				Code string `json:"errorCode"`
			} `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &response) != nil {
		return ""
	}
	if response.Error.Status == "NOT_FOUND" || (response.Error.Status == "" && cloudhttp.Status(err, 404)) {
		return "NOT_FOUND"
	}
	for _, item := range response.Error.Details {
		switch item.Code {
		case "UNREGISTERED", "INVALID_REGISTRATION_TOKEN", "NOT_FOUND":
			return item.Code
		}
	}
	return ""
}

// remove re-reads only refused registrations in the owner's transaction.
// A recent "not registered" response can be an FCM propagation delay.
func (d Delivery) remove(ctx context.Context, c apix.Call, invalid map[string]string) error {
	uid := c.Tenant()
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	since := d.Clock.Now().Add(-10 * time.Minute)
	return d.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		expired, lookupErr := expiredDevices(tx, parent, uid, since, invalid)
		if lookupErr != nil {
			return lookupErr
		}
		for _, ref := range expired {
			if err := tx.Delete(ref); err != nil {
				return err
			}
		}
		return nil
	})
}

func expiredDevices(tx *docstore.Tx, parent docstore.Ref, uid string, since time.Time, invalid map[string]string) ([]docstore.Ref, error) {
	var expired []docstore.Ref
	for chunk := range slices.Chunk(slices.Sorted(maps.Keys(invalid)), 30) {
		rows, err := tx.ScanChildren(parent, docstore.GroupScan{
			Collection: "fcm_tokens", Fields: []string{"token", "created_at"}, Limit: 500,
			Filters: []docstore.Filter{{Field: "token", Operator: "in", Value: chunk}},
		})
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			code := invalid[storedString(row.Fields["token"])]
			if code == "" {
				continue
			}
			if created, ok := row.Fields["created_at"].(time.Time); ok && code != "INVALID_REGISTRATION_TOKEN" && created.After(since) {
				continue
			}
			id := row.Path[strings.LastIndex(row.Path, "/")+1:]
			ref, refErr := docstore.Doc("users", uid, "fcm_tokens", id)
			if refErr != nil {
				return nil, refErr
			}
			expired = append(expired, ref)
		}
	}
	return expired, nil
}
