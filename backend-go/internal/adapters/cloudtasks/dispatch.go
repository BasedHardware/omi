// Package cloudtasks dispatches named HTTP tasks with OIDC authentication.
package cloudtasks

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Config fixes the queue and authorized HTTP target.
type Config struct {
	Endpoint                         cloudhttp.Config
	Token                            cloudhttp.Token
	Project, Location, Queue         string
	Target, ServiceAccount, Audience string
}

// Dispatcher creates v2 HTTP tasks.
type Dispatcher struct {
	client *cloudhttp.Client
	cfg    Config
	path   string
}

var _ users.TaskDispatcher = (*Dispatcher)(nil)

func valid(s string) bool {
	return s != "" && len(s) <= 500 && strings.Trim(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_") == ""
}

// New binds the destination so payloads cannot select an OIDC recipient.
func New(cfg Config) (*Dispatcher, error) {
	target, err := url.Parse(cfg.Target)
	if err != nil || target.Scheme != "https" || target.Host == "" || target.User != nil || cfg.ServiceAccount == "" || cfg.Token == nil {
		return nil, errors.New("cloudtasks: invalid target")
	}
	if !valid(cfg.Project) || !valid(cfg.Location) || !valid(cfg.Queue) {
		return nil, errors.New("cloudtasks: invalid queue")
	}
	if cfg.Audience == "" {
		cfg.Audience = cfg.Target
	}
	client, err := cloudhttp.New(cfg.Endpoint)
	if err != nil {
		return nil, err
	}
	return &Dispatcher{client, cfg, "projects/" + cfg.Project + "/locations/" + cfg.Location + "/queues/" + cfg.Queue + "/tasks"}, nil
}

// Dispatch returns false without an error only for a provider-confirmed duplicate.
func (d *Dispatcher) Dispatch(ctx context.Context, call apix.Call, id string, payload []byte, schedule time.Time) (bool, error) {
	if err := call.Err(); err != nil {
		return false, err
	}
	if len(payload) > 1<<20 {
		return false, cloudhttp.ErrLimit
	}
	if !valid(id) || !json.Valid(payload) {
		return false, errors.New("cloudtasks: invalid task")
	}
	name := d.path + "/" + id
	task := map[string]any{"name": name, "dispatchDeadline": "1500s", "httpRequest": map[string]any{
		"httpMethod": http.MethodPost, "url": d.cfg.Target, "body": payload,
		"headers":   map[string]string{"Content-Type": "application/json"},
		"oidcToken": map[string]string{"serviceAccountEmail": d.cfg.ServiceAccount, "audience": d.cfg.Audience},
	}}
	if !schedule.IsZero() {
		task["scheduleTime"] = schedule.UTC().Format(time.RFC3339Nano)
	}
	data, err := d.client.JSON(ctx, cloudhttp.Request{Path: "/v2/" + d.path, Token: d.cfg.Token, Limit: 65536}, map[string]any{"task": task}, 2<<20)
	if cloudhttp.Status(err, http.StatusConflict) {
		var conflict struct {
			Error struct {
				Status string `json:"status"`
			} `json:"error"`
		}
		if json.Unmarshal(data, &conflict) == nil && conflict.Error.Status == "ALREADY_EXISTS" {
			return false, nil
		}
	}
	if err != nil {
		return false, err
	}
	var ack struct {
		Name string `json:"name"`
	}
	if json.Unmarshal(data, &ack) != nil || ack.Name != name {
		return false, errors.New("cloudtasks: missing task receipt")
	}
	return true, nil
}
