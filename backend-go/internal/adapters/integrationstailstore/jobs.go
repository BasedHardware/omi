package integrationstailstore

import (
	"context"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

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
		job = tail.Job{}
		ok, e := tx.Get(ref, &job)
		if e != nil {
			return e
		}
		if !ok {
			return refusal(404, "Import job not found")
		}
		if job.Owner != owner {
			return refusal(403, "Not authorized to modify this import job")
		}
		active := job.Status == "pending" || job.Status == "processing"
		if remove {
			if active {
				return refusal(409, "Cancel the in-progress import before deleting it")
			}
			return tx.Delete(ref)
		}
		if !active {
			return refusal(409, "Only a pending or processing import can be cancelled")
		}
		reason := "Cancelled by user"
		job.ID = id
		job.Status = "cancelled"
		job.Error = &reason
		if job.Source != nil && *job.Source != "limitless" && *job.Source != "transcript_files" {
			job.Source = nil
		}
		return tx.Update(ref, fields{"status": job.Status, "error": reason})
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
