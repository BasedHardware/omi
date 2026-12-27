package integrationstailstore

import (
	"context"
	"encoding/json"
	"math"
	"regexp"
	"strconv"
	"strings"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func invalidJob() error {
	return &apix.Error{Status: 500, Reason: "integration_rejected", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func refusal(status int, detail string) error {
	return &apix.Error{Status: status, Reason: "integration_rejected", Detail: detail}
}

// Change checks ownership and active status inside the commit fence.
func (s Store) Change(ctx context.Context, c apix.Call, id string, remove bool) (tail.Job, error) {
	var job tail.Job
	ref, err := docstore.Doc("import_jobs", id)
	if err != nil {
		return job, err
	}
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var row fields
		found, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		if len(row) == 0 || !found {
			return refusal(404, "Import job not found")
		}
		if _, ok := row["uid"]; !ok {
			return invalidJob()
		}
		if row["uid"] != owner {
			return refusal(403, "Not authorized to modify this import job")
		}
		processing := row["status"] == "processing"
		active := processing || row["status"] == "pending"
		if remove {
			if active {
				return refusal(409, "Cancel the in-progress import before deleting it")
			}
			return tx.Delete(ref)
		}
		if !active {
			return refusal(409, "Only a pending or processing import can be cancelled")
		}
		return tx.Update(ref, fields{"status": "cancelled", "error": "Cancelled by user", "cancellation_pending": processing})
	})
	if err != nil || remove {
		return job, err
	}
	// The worker can settle counters between cancellation and response.
	return s.cancelledJob(ctx, c, ref)
}

func (s Store) cancelledJob(ctx context.Context, c apix.Call, ref docstore.Ref) (tail.Job, error) {
	var job tail.Job
	owner := c.Tenant()
	err := s.Docs.FencedRead(ctx, c, owner, func(tx *docstore.Tx) error {
		var row fields
		found, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		if !found || len(row) == 0 {
			return refusal(404, "Import job not found")
		}
		if _, ok := row["uid"]; !ok {
			return invalidJob()
		}
		if row["uid"] != owner {
			return refusal(403, "Not authorized to view this import job")
		}
		view, valid := cancelledView(row)
		job = view
		if !valid {
			return invalidJob()
		}
		return nil
	})
	return job, err
}

// Patch updates both link records atomically after checking the owner.
func (s Store) Patch(ctx context.Context, c apix.Call, id string, patch map[string]bool) error {
	mirror, err := docstore.Doc("users", c.Tenant(), "channel_links", id)
	if err != nil {
		return err
	}
	identity, err := docstore.Doc("channel_identities", id)
	if err != nil {
		return err
	}
	data := fields{}
	for k, v := range patch {
		switch k {
		case "visible_in_app", "voice_notes", "keep_private_memories_in_app", "insights":
			data[k] = v
		default:
			return refusal(400, "Invalid link settings")
		}
	}
	if len(data) == 0 {
		return refusal(400, "Invalid link settings")
	}
	owner := c.Tenant()
	return s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var link, record fields
		found, e := tx.Get(identity, &link)
		if e != nil {
			return e
		}
		ok, e := tx.Get(mirror, &record)
		if e != nil {
			return e
		}
		if !found || !ok || link["uid"] != owner {
			return refusal(404, "Link not found")
		}
		if e = tx.Update(identity, data); e != nil {
			return e
		}
		return tx.Update(mirror, data)
	})
}

// cancelledView projects only ImportJobResponse fields. Cancellation
// writes the boolean and status before the worker can settle the counters.
func cancelledView(row fields) (tail.Job, bool) {
	id, ok := row["id"].(string)
	status := jobStatus(row["status"])
	pending, validPending := row["cancellation_pending"].(bool)
	if !validPending && row["cancellation_pending"] != nil {
		return tail.Job{}, false
	}
	job := tail.Job{ID: id, Status: status, CancellationPending: pending}
	if !ok {
		return job, false
	}
	if source, ok := row["source_type"].(string); ok && (source == "limitless" || source == "transcript_files") {
		job.Source = &source
	}
	for k, dest := range map[string]**string{"created_at": &job.Date, "error": &job.Error} {
		if row[k] != nil {
			v, valid := row[k].(string)
			if !valid {
				return job, false
			}
			*dest = &v
		}
	}
	for k, dest := range map[string]**json.Number{"total_files": &job.Total, "processed_files": &job.Processed, "conversations_created": &job.Created, "conversations_skipped": &job.Skipped} {
		if row[k] != nil {
			*dest = storedInteger(row[k])
			if *dest == nil {
				return job, false
			}
		}
	}
	return job, true
}

func jobStatus(value any) string {
	status, ok := value.(string)
	if !ok {
		return "failed"
	}
	switch status {
	case "pending", "processing", "completed", "cancelled", "failed":
		return status
	}
	return "failed"
}

var decimalCounter = regexp.MustCompile(`^([+-]?[0-9](?:_?[0-9])*)(?:\.0+)?$`)

// Pydantic accepts exact integer floats, booleans and decimal strings.
// Use Number to preserve integer JSON even outside Firestore's int64 range.
func storedInteger(value any) *json.Number {
	var raw string
	switch v := value.(type) {
	case int64:
		raw = strconv.FormatInt(v, 10)
	case float64:
		if math.IsInf(v, 0) || math.Trunc(v) != v {
			return nil
		}
		raw = strconv.FormatFloat(v, 'f', 0, 64)
	case bool:
		raw = "0"
		if v {
			raw = "1"
		}
	case string:
		parts := decimalCounter.FindStringSubmatch(strings.TrimSpace(v))
		if parts == nil {
			return nil
		}
		raw = strings.TrimLeft(strings.ReplaceAll(parts[1], "_", ""), "+-0")
		if raw == "" {
			raw = "0"
		} else if parts[1][0] == '-' {
			raw = "-" + raw
		}
	default:
		return nil
	}
	n := json.Number(raw)
	return &n
}
