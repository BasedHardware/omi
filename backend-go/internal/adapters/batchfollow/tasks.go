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
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// NamedTasks only creates named delivery hints. The Python outbox or v3
// pending record owns the work and the receiving Python service runs it.
type NamedTasks struct {
	Client   *cloudtasks.Service
	Project  string
	Location string
	V3       Dispatch
}

type taskPayload struct {
	Kind  string `json:"kind,omitempty"`
	Key   string `json:"key,omitempty"`
	Token string `json:"task_token,omitempty"`
	Owner string `json:"uid,omitempty"`
}

// WakeEnrichment matches the Python task envelope and pinned queue route.
func (n NamedTasks) WakeEnrichment(ctx context.Context, g queue.Guarded, task EnrichmentTask) error {
	payload := taskPayload{Kind: "sync_reprocess", Key: task.RowID, Token: task.Token}
	return n.send(ctx, g, task.Dispatch, task.Name, task.DueAt, payload)
}

// WakeV3 dispatches the existing owner reconcile callback with a stable name.
func (n NamedTasks) WakeV3(ctx context.Context, g queue.Guarded, owner, wakeName string) error {
	if g.Tenant() != owner {
		return ErrConfiguration
	}
	return n.send(ctx, g, n.V3, wakeName, time.Time{}, taskPayload{Owner: owner})
}

func (n NamedTasks) send(ctx context.Context, g docstore.Live, d Dispatch, name string, due time.Time, payload taskPayload) error {
	if err := g.Err(); err != nil {
		return err
	}
	if n.Client == nil || d.Queue == "" || d.Handler == "" || d.Audience == "" || d.InvokerSA == "" {
		return ErrConfiguration
	}
	parent := d.Queue
	if !strings.HasPrefix(parent, "projects/") {
		if !component(n.Project) || !component(n.Location) || !component(parent) {
			return ErrConfiguration
		}
		parent = "projects/" + n.Project + "/locations/" + n.Location + "/queues/" + parent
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
	if api, ok := errors.AsType[*googleapi.Error](err); ok && api.Code == http.StatusConflict {
		return nil
	}
	return errTaskUnavailable
}

var errTaskUnavailable = errors.New("batch follow-up: task dispatcher unavailable")
