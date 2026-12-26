package integrationsstore

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"path"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func (s *Store) jobs(ctx context.Context, call apix.Call, limit int) ([]integrations.ImportJob, error) {
	out := []integrations.ImportJob{}
	owner := call.Tenant()
	scan := docstore.GroupScan{Collection: "import_jobs", Fields: []string{"uid", "id", "status", "source_type", "cancellation_pending",
		"total_files", "processed_files", "conversations_created", "conversations_skipped", "created_at", "error", "heartbeat_at", "lease_expires_at", "started_at", "upload_blob", "upload_bucket"},
		Filters: []docstore.Filter{{Field: "uid", Operator: "==", Value: owner}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
	}
	// The deletion marker's read-write transaction brackets the root-collection
	// query, which has no Tx.ScanChildren equivalent. The callback performs no writes.
	var rows []docstore.ScanRow
	err := s.transact(ctx, call, s.docs.Fenced, func(_ *docstore.Tx) error {
		var e error
		rows, e = pages(scan, limit, func(page docstore.GroupScan) ([]docstore.ScanRow, error) {
			return s.docs.ScanCollection(ctx, page)
		})
		return e
	})
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		if row.Fields["uid"] != owner {
			continue
		}
		current, e := s.reap(ctx, call, path.Base(row.Path), row.Fields)
		if e != nil {
			return nil, e
		}
		if parsed, ok := integrations.JobView(current, false); ok {
			out = append(out, parsed)
		}
	}
	return out, nil
}

func (s *Store) job(ctx context.Context, call apix.Call, id string) (integrations.ImportJob, error) {
	owner := call.Tenant()
	var out integrations.ImportJob
	notFound := responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "Import job not found")
	if !integrations.DocumentID(id) {
		return out, notFound
	}
	var row map[string]any
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		var e error
		row, e = get(tx, "import_jobs", id)
		return e
	})
	if err != nil {
		return out, err
	}
	if len(row) == 0 {
		return out, notFound
	}
	if _, ok := row["uid"]; !ok {
		return out, internalReadError()
	}
	if row["uid"] != owner {
		return out, responseError(http.StatusForbidden, apix.ReasonInvalidRequest, "Not authorized to view this import job")
	}
	row, err = s.reap(ctx, call, id, row)
	if err != nil {
		return out, err
	}
	out, ok := integrations.JobView(row, true)
	if !ok {
		return out, internalReadError()
	}
	return out, nil
}

func stale(job map[string]any, now time.Time) bool {
	if job["status"] != "pending" && job["status"] != "processing" {
		return false
	}
	if pyvalue.Truthy(job["upload_bucket"]) && pyvalue.Truthy(job["upload_blob"]) {
		return false
	}
	var latest time.Time
	for _, k := range []string{"lease_expires_at", "heartbeat_at", "started_at", "created_at"} {
		var stamp time.Time
		switch v := job[k].(type) {
		case time.Time:
			stamp = v
		case string:
			if t, _, e := parseDate(strings.TrimSpace(v)); e == nil {
				stamp = t
			}
		}
		if stamp.After(latest) {
			latest = stamp
		}
	}
	return !latest.IsZero() && latest.Before(now.Add(-30*time.Minute))
}

const interrupted = "Import was interrupted before completion. Please re-upload your export to continue; already imported conversations will be skipped."

func (s *Store) reap(ctx context.Context, c apix.Call, id string, prior map[string]any) (map[string]any, error) {
	if prior["id"] != id || !stale(prior, s.Clock.Now()) {
		return prior, nil
	}
	ref, err := docstore.Doc("import_jobs", id)
	if err != nil {
		return prior, c.Err()
	}
	owner := c.Tenant()
	now := s.Clock.Now().UTC()
	result := prior
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		result = prior
		var row map[string]any
		found, e := tx.Get(ref, &row)
		if e != nil || !found || row["uid"] != owner || !stale(row, now) {
			return e
		}
		updates := map[string]any{"status": "failed", "error": interrupted, "completed_at": strings.TrimSuffix(timestamp(now), "Z") + "+00:00", "cancellation_pending": false}
		if e = tx.Update(ref, updates); e != nil {
			return e
		}
		maps.Copy(row, updates)
		if _, ok := row["id"]; !ok {
			row["id"] = id
		}
		result = row
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return nil, s.deletionRefusal(ctx, owner, err)
	}
	if err != nil {
		return prior, c.Err()
	}
	return result, nil
}

func timestamp(t time.Time) string {
	t = t.Truncate(time.Microsecond)
	if t.Nanosecond() == 0 {
		return t.Format(time.RFC3339)
	}
	return t.Format("2006-01-02T15:04:05.000000Z07:00")
}
