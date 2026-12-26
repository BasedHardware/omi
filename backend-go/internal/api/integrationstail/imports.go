package integrationstail

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Jobs checks ownership and status in the same transaction as the change.
type Jobs interface {
	Change(context.Context, apix.Call, string, bool) (Job, error)
}

// Job is the released progress response, including nulls for absent legacy fields.
type Job struct {
	CancellationPending  bool    `json:"cancellation_pending"`
	ID                   string  `json:"job_id"`
	Status               string  `json:"status"`
	SourceType           *string `json:"source_type"`
	TotalFiles           *int64  `json:"total_files"`
	ProcessedFiles       *int64  `json:"processed_files"`
	ConversationsCreated *int64  `json:"conversations_created"`
	ConversationsSkipped *int64  `json:"conversations_skipped"`
	CreatedAt            *string `json:"created_at"`
	Error                *string `json:"error"`
}

func jobID(in apix.Input) (string, *apix.Error) {
	id := in.Path("job_id")
	if id == "" || strings.Contains(id, "/") || id == "." || id == ".." {
		return "", reject(404, "Import job not found")
	}
	return id, nil
}
func (p Ports) cancel(ctx context.Context, c apix.Call, id string) (Job, error) {
	return p.Jobs.Change(ctx, c, id, false)
}
func (p Ports) remove(ctx context.Context, c apix.Call, id string) (result, error) {
	_, err := p.Jobs.Change(ctx, c, id, true)
	return result{"job_id": id, "status": "ok"}, err
}

// JobUnit mounts only the job mutations. Upload and cleanup need separate providers.
func JobUnit(jobs Jobs) apix.Unit {
	p := Ports{Jobs: jobs}
	routes := []apix.Route{
		route("POST", "/v1/import/jobs/{job_id}/cancel", apix.BodyNone, apix.Typed(jobID, p.cancel, body[Job])),
		route("DELETE", "/v1/import/jobs/{job_id}", apix.BodyNone, apix.Typed(jobID, p.remove, body[result])),
	}
	for i := range routes {
		routes[i].Policy.DataDomain = apix.DomainConversations
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "import-jobs", Reasons: Reasons(), Routes: routes}
}
