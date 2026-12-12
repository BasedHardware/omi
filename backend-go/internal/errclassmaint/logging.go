package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// LoggingURL is the production entries:list endpoint; tests inject a local transport.
	LoggingURL = "https://logging.googleapis.com/v2/entries:list"
	// LoggingReadScope is the scope for the dedicated logging-viewer token.
	LoggingReadScope = "https://www.googleapis.com/auth/logging.read"
	// LoggingViewer is Python's dedicated read identity.
	LoggingViewer = "omi-errclass-sentinel@based-hardware.iam.gserviceaccount.com"
	loggingScope  = `((resource.type="cloud_run_revision" AND (resource.labels.service_name="backend"` +
		` OR resource.labels.service_name="backend-sync" OR resource.labels.service_name="backend-integration"` +
		` OR resource.labels.service_name="backend-sync-backfill" OR resource.labels.service_name="backend-listen"))` +
		` OR (resource.type="k8s_container" AND resource.labels.cluster_name="prod-omi-gke" AND` +
		` (resource.labels.pod_name:"batch-pipeline-worker" OR resource.labels.pod_name:"pusher"` +
		` OR resource.labels.pod_name:"backend-listen")))`
)

// LoggingPost sends JSON to entries:list with the impersonated identity. It returns the
// status even on a decode failure and must neither retry pages nor log request/response bodies.
// The caller supplies a context with the per-request deadline.
type LoggingPost func(ctx context.Context, g queue.Guarded, body []byte) (status int, response []byte, err error)

// LoggingReader translates the bounded read port to Cloud Logging's entries:list JSON.
type LoggingReader struct {
	project string
	post    LoggingPost
}

// NewLoggingReader binds the adapter to a project and its authorized transport.
func NewLoggingReader(project string, post LoggingPost) (*LoggingReader, error) {
	if project == "" || post == nil {
		return nil, ErrInvalid
	}
	return &LoggingReader{project: project, post: post}, nil
}

type logRequest struct {
	ResourceNames []string `json:"resourceNames"`
	Filter        string   `json:"filter"`
	OrderBy       string   `json:"orderBy"`
	PageSize      int      `json:"pageSize"`
	PageToken     string   `json:"pageToken"`
}

type logPage struct {
	Entries   []Entry `json:"entries"`
	NextToken string  `json:"nextPageToken"`
}

func loggingFilter(q Query) string {
	filter := `severity>=ERROR AND timestamp>="` + loggingTime(q.Start) +
		`" AND timestamp<="` + loggingTime(q.End) + `" AND ` + loggingScope
	switch q.Pass {
	case MainPass:
		return filter + ` AND NOT textPayload=~"^(WARNING|INFO|DEBUG)"`
	case WarningPass:
		return filter + ` AND textPayload=~"^WARNING"`
	}
	return filter
}

func loggingTime(at time.Time) string {
	at = at.UTC().Truncate(time.Microsecond)
	if at.Nanosecond() != 0 {
		return at.Format("2006-01-02T15:04:05.000000Z")
	}
	return at.Format(time.RFC3339)
}

// Read returns the bounded pass, including entries examined before a failed page.
func (r *LoggingReader) Read(ctx context.Context, g queue.Guarded, q Query) (LogRead, error) {
	if q.Pass != MainPass && q.Pass != WarningPass || q.Pages < 1 || q.Pages > rules.MaxEntries/rules.MaxPage ||
		q.Examine < 1 || q.Examine > rules.MaxEntries || q.Limit < 1 || q.Limit > rules.MaxPage {
		return LogRead{Stop: StopRead}, nil
	}
	request := logRequest{
		ResourceNames: []string{"projects/" + r.project}, Filter: loggingFilter(q),
		OrderBy: "timestamp asc", PageSize: q.Limit,
	}
	var read LogRead
	for range q.Pages {
		request.PageSize = min(q.Limit, q.Examine-len(read.Entries))
		page, stop, err := r.page(ctx, g, request)
		if err != nil {
			return read, err
		}
		if stop != "" {
			read.Stop = stop
			return read, nil
		}
		remaining := q.Examine - len(read.Entries)
		read.Entries = append(read.Entries, page.Entries[:min(remaining, len(page.Entries))]...)
		if len(page.Entries) > remaining || len(read.Entries) == q.Examine && page.NextToken != "" {
			read.Stop = StopEntries
			return read, nil
		}
		if page.NextToken == "" {
			return read, nil
		}
		request.PageToken = page.NextToken
	}
	read.Stop = StopPages
	return read, nil
}

func (r *LoggingReader) page(ctx context.Context, g queue.Guarded, request logRequest) (logPage, Stop, error) {
	if err := g.Err(); err != nil {
		return logPage{}, "", err
	}
	if err := ctx.Err(); err != nil {
		if errors.Is(err, context.DeadlineExceeded) {
			return logPage{}, StopDeadline, nil
		}
		return logPage{}, "", err
	}
	body, err := json.Marshal(request)
	if err != nil {
		return logPage{}, StopRead, nil
	}
	call, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	status, raw, err := r.post(call, g, body)
	var page *logPage
	switch {
	case errors.Is(call.Err(), context.Canceled):
		return logPage{}, "", call.Err()
	case interruptsJob(err):
		return logPage{}, "", err
	case status == 403:
		return logPage{}, StopPermission, nil
	case errors.Is(call.Err(), context.DeadlineExceeded), errors.Is(err, context.DeadlineExceeded):
		return logPage{}, StopDeadline, nil
	case err != nil || status != 200 || json.Unmarshal(raw, &page) != nil || page == nil:
		return logPage{}, StopRead, nil
	}
	return *page, "", nil
}
