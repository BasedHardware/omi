// Package fcm sends single-device Firebase HTTP v1 notifications.
package fcm

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Sender never owns or mutates the registration store.
type Sender struct {
	client *cloudhttp.Client
	token  cloudhttp.Token
	path   string
}

var _ usernotifications.PushSender = (*Sender)(nil)

// New binds a Firebase project and an OAuth access token source.
func New(endpoint cloudhttp.Config, project string, token cloudhttp.Token) (*Sender, error) {
	if project == "" || strings.ContainsAny(project, "/?#.%") || token == nil {
		return nil, errors.New("fcm: invalid project or credentials")
	}
	client, err := cloudhttp.New(endpoint)
	if err != nil {
		return nil, err
	}
	return &Sender{client, token, "/v1/projects/" + project + "/messages:send"}, nil
}

// Send keeps malformed payloads and transient errors separate from stale registrations.
func (s *Sender) Send(ctx context.Context, call apix.Call, msg usernotifications.DeviceMessage) (usernotifications.PushResult, error) {
	var result usernotifications.PushResult
	if err := call.Err(); err != nil {
		return result, err
	}
	if msg.Token == "" {
		return result, errors.New("fcm: missing token")
	}
	message := map[string]any{"token": msg.Token}
	if msg.Title != "" || msg.Body != "" {
		message["notification"] = map[string]string{"title": msg.Title, "body": msg.Body}
	}
	if len(msg.Data) > 0 {
		message["data"] = msg.Data
	}
	data, err := s.client.JSON(ctx, cloudhttp.Request{Path: s.path, Token: s.token, Limit: 65536}, map[string]any{"message": message}, 65536)
	if err != nil {
		if (cloudhttp.Status(err, http.StatusBadRequest) || cloudhttp.Status(err, http.StatusNotFound)) && stale(data) {
			return usernotifications.PushResult{StaleToken: true}, nil
		}
		return result, err
	}
	var ack struct {
		Name string `json:"name"`
	}
	if json.Unmarshal(data, &ack) != nil || ack.Name == "" {
		return result, errors.New("fcm: invalid receipt")
	}
	result.Name = ack.Name
	return result, nil
}

func permanent(code string) bool {
	// NOT_FOUND can refer to the Firebase project, even for a valid token.
	return code == "UNREGISTERED" || code == "INVALID_REGISTRATION_TOKEN"
}

func stale(raw []byte) bool {
	var envelope struct {
		Error struct {
			Status  string `json:"status"`
			Message string `json:"message"`
			Details []struct {
				Type       string `json:"@type"`
				Code       string `json:"errorCode"`
				Violations []struct {
					Field string `json:"field"`
				} `json:"fieldViolations"`
			} `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &envelope) != nil {
		return false
	}
	e := envelope.Error
	if permanent(e.Status) {
		return true
	}
	for _, d := range e.Details {
		if d.Type == "type.googleapis.com/google.firebase.fcm.v1.FcmError" && permanent(d.Code) {
			return true
		}
		for _, v := range d.Violations {
			if e.Status == "INVALID_ARGUMENT" && v.Field == "message.token" {
				return true
			}
		}
	}
	return e.Status == "INVALID_ARGUMENT" && e.Message == "The registration token is not a valid FCM registration token"
}
