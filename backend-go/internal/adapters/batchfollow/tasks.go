package batchfollow

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/googleapi"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// NamedTasks only creates named delivery hints. The Python outbox or v3
// pending record owns the work and the receiving Python service runs it.
type NamedTasks struct {
	Client   *cloudtasks.Service
	Project  string
	Location string
}

type taskPayload struct {
	Kind  string `json:"kind,omitempty"`
	Key   string `json:"key,omitempty"`
	Token string `json:"task_token,omitempty"`
	// A v3 wake names its source instead of an outbox row.
	UID          string `json:"uid,omitempty"`
	Conversation string `json:"conversation_id,omitempty"`
}

type audioPayload struct {
	Kind    string `json:"kind"`
	UID     string `json:"uid"`
	Session string `json:"session"`
}

func (n NamedTasks) send(ctx context.Context, g docstore.Live, d Dispatch, name string, due time.Time, payload any) error {
	if err := g.Err(); err != nil {
		return err
	}
	if n.Client == nil || d.Queue == "" || d.Handler == "" || d.Audience == "" || d.InvokerSA == "" {
		return ErrConfiguration
	}
	parent := n.parent(d.Queue)
	if parent == "" {
		return ErrConfiguration
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return ErrConfiguration
	}
	task := &cloudtasks.Task{
		Name: parent + "/tasks/" + name,
		HttpRequest: &cloudtasks.HttpRequest{
			Url: d.Handler, HttpMethod: http.MethodPost,
			Headers:   map[string]string{"Content-Type": "application/json"},
			Body:      base64.StdEncoding.EncodeToString(body),
			OidcToken: &cloudtasks.OidcToken{Audience: d.Audience, ServiceAccountEmail: d.InvokerSA},
		},
	}
	if !due.IsZero() {
		task.ScheduleTime = due.Format(time.RFC3339)
	}
	_, err = n.Client.Projects.Locations.Queues.Tasks.Create(parent, &cloudtasks.CreateTaskRequest{Task: task}).Context(ctx).Do()
	if err == nil {
		return nil
	}
	if api, ok := errors.AsType[*googleapi.Error](err); ok {
		switch api.Code {
		case http.StatusConflict:
			return nil
		case http.StatusForbidden:
			return errTaskForbidden
		}
	}
	return errTaskUnavailable
}

var errTaskForbidden = errors.New("batch follow-up: task dispatch forbidden")
var errTaskUnavailable = errors.New("batch follow-up: task dispatcher unavailable")

func (n NamedTasks) parent(queue string) string {
	if strings.HasPrefix(queue, "projects/") {
		return queue
	}
	if !component(n.Project) || !component(n.Location) || !component(queue) {
		return ""
	}
	return "projects/" + n.Project + "/locations/" + n.Location + "/queues/" + queue
}

func component(s string) bool {
	return s != "" && s != "." && s != ".." && !strings.ContainsAny(s, "/\\") &&
		strings.IndexFunc(s, func(c rune) bool { return c < 32 }) < 0
}
