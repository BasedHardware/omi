package integrationstailstore

import (
	"context"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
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
		view, valid := integrations.JobView(row, true)
		job = tail.Job(view)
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
