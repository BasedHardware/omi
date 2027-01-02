package integrationstail

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"path"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Jobs checks ownership and status in the same transaction as the change.
type Jobs interface {
	Change(context.Context, apix.Call, string, bool) (Job, error)
}

// Imports admits quota, stages bytes and dispatches work or compensates on failure.
type Imports interface {
	Start(context.Context, apix.Call, Upload) (string, error)
}

// Upload is a single bounded file and its import options.
type Upload struct {
	Source, Filename, Language, Zone, Origin string
	Data                                     []byte
}

// Job preserves null counters on initial admission and for legacy jobs.
type Job struct {
	CancellationPending bool         `json:"cancellation_pending" firestore:"cancellation_pending"`
	ID                  string       `json:"job_id" firestore:"id"`
	Status              string       `json:"status" firestore:"status"`
	Source              *string      `json:"source_type" firestore:"source_type"`
	Total               *json.Number `json:"total_files" firestore:"total_files"`
	Processed           *json.Number `json:"processed_files" firestore:"processed_files"`
	Created             *json.Number `json:"conversations_created" firestore:"conversations_created"`
	Skipped             *json.Number `json:"conversations_skipped" firestore:"conversations_skipped"`
	Date                *string      `json:"created_at" firestore:"created_at"`
	Error               *string      `json:"error" firestore:"error"`
	Owner               string       `json:"-" firestore:"uid"`
}

const maxFile = 100 << 20

func filePart(in apix.Input) (Upload, *apix.Error) {
	var u Upload
	typ, params, err := mime.ParseMediaType(in.Header("Content-Type"))
	if err != nil || typ != "multipart/form-data" || params["boundary"] == "" {
		return u, invalid()
	}
	reader := multipart.NewReader(bytes.NewReader(in.Body), params["boundary"])
	for {
		part, e := reader.NextRawPart()
		if errors.Is(e, io.EOF) {
			break
		}
		if e != nil || part.FormName() != "file" || u.Filename != "" || part.FileName() == "" {
			return u, invalid()
		}
		u.Filename = path.Base(strings.ReplaceAll(part.FileName(), "\\", "/"))
		u.Data, e = io.ReadAll(io.LimitReader(part, maxFile+1))
		if e != nil {
			return u, invalid()
		}
		if len(u.Data) > maxFile {
			return u, reject(413, "File too large")
		}
	}
	if u.Filename == "" {
		return u, invalid()
	}
	u.Language = query(in, "language", "en")
	return u, nil
}
func transcript(in apix.Input) (Upload, *apix.Error) {
	u, err := filePart(in)
	if err != nil {
		return u, err
	}
	u.Source = "transcript_files"
	u.Zone = query(in, "tz", "UTC")
	u.Origin = query(in, "origin", "other")
	u.Language = strings.TrimSpace(u.Language)
	if !regexp.MustCompile("^[A-Za-z0-9_-]{1,16}$").MatchString(u.Language) {
		u.Language = "en"
	}
	switch strings.ToLower(path.Ext(u.Filename)) {
	case ".zip", ".srt", ".vtt", ".txt":
	default:
		return u, reject(400, "Upload a .zip, .srt, .vtt or .txt file")
	}
	if u.Origin != "plaud" && u.Origin != "other" {
		return u, reject(400, "origin must be one of: other, plaud")
	}
	return u, nil
}
func limitless(in apix.Input) (Upload, *apix.Error) {
	u, err := filePart(in)
	if err != nil {
		return u, err
	}
	u.Source = "limitless"
	if !strings.HasSuffix(u.Filename, ".zip") {
		return u, reject(400, "File must be a ZIP archive")
	}
	return u, nil
}
func (p Ports) start(ctx context.Context, c apix.Call, u Upload) (Job, error) {
	id, err := p.Imports.Start(ctx, c, u)
	return Job{ID: id, Status: "pending", Source: &u.Source}, err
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
func (p Ports) importRoutes() []apix.Route {
	upload := func(pattern string, decode func(apix.Input) (Upload, *apix.Error)) apix.Route {
		r := route("POST", pattern, maxFile+(1<<20), apix.Typed(decode, p.start, body[Job]))
		r.Policy.Headers = []string{"Content-Type"}
		return r
	}
	routes := []apix.Route{
		upload("/v1/import/limitless", limitless),
		limited(upload("/v1/import/transcripts", transcript), "import:upload", 30, time.Hour, apix.OutageRefuse),
		route("DELETE", "/v1/import/limitless/conversations", apix.BodyNone, apix.NoInputJSON(func(context.Context, apix.Call) (result, error) {
			return result{"deleted_count": 0, "message": "Successfully deleted 0 Limitless conversations"}, nil
		})),
	}
	routes = append(routes, p.jobRoutes()...)
	for i := range routes {
		routes[i].Policy.DataDomain = apix.DomainConversations
	}
	return routes
}

func (p Ports) jobRoutes() []apix.Route {
	return []apix.Route{
		route("POST", "/v1/import/jobs/{job_id}/cancel", apix.BodyNone, apix.Typed(jobID, p.cancel, body[Job])),
		route("DELETE", "/v1/import/jobs/{job_id}", apix.BodyNone, apix.Typed(jobID, p.remove, body[result])),
	}
}

// JobUnit mounts only the job mutations. Upload and cleanup need separate providers.
func JobUnit(jobs Jobs) apix.Unit {
	routes := (Ports{Jobs: jobs}).jobRoutes()
	for i := range routes {
		routes[i].Policy.DataDomain = apix.DomainConversations
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "import-jobs", Reasons: Reasons(), Routes: routes}
}
