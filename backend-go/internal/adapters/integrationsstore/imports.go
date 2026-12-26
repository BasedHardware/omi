package integrationsstore

import (
	"context"
	"net/http"

	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) jobs(ctx context.Context, call apix.Call, limit int) ([]integrations.ImportJob, error) {
	out := []integrations.ImportJob{}
	owner := call.Tenant()
	scan := docstore.GroupScan{Collection: "import_jobs", Fields: []string{"uid", "id", "status", "source_type", "cancellation_pending",
		"total_files", "processed_files", "conversations_created", "conversations_skipped", "created_at", "error"},
		Filters: []docstore.Filter{{Field: "uid", Operator: "==", Value: owner}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
	}
	// The deletion marker's read-write transaction brackets the root-collection
	// query, which has no Tx.ScanChildren equivalent. The callback performs no writes.
	err := s.transactRead(ctx, call, s.docs.Fenced, func(_ *docstore.Tx) error {
		rows, err := pages(scan, limit, func(page docstore.GroupScan) ([]docstore.ScanRow, error) {
			return s.docs.ScanCollection(ctx, page)
		})
		if err != nil {
			return err
		}
		out = make([]integrations.ImportJob, 0, len(rows))
		for _, row := range rows {
			if parsed, ok := jobView(row.Fields, false); ok && row.Fields["uid"] == owner {
				out = append(out, parsed)
			}
		}
		return nil
	})
	return out, err
}

func (s *Store) job(ctx context.Context, call apix.Call, id string) (integrations.ImportJob, error) {
	owner := call.Tenant()
	var out integrations.ImportJob
	notFound := responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "Import job not found")
	if !integrations.DocumentID(id) {
		return out, notFound
	}
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		row, err := get(tx, "import_jobs", id)
		if err != nil {
			return err
		}
		if len(row) == 0 {
			return notFound
		}
		if row["uid"] != owner {
			return responseError(http.StatusForbidden, apix.ReasonInvalidRequest, "Not authorized to view this import job")
		}
		var valid bool
		out, valid = jobView(row, true)
		if !valid {
			return responseError(http.StatusInternalServerError, integrationapi.ReadFailed, "Internal Server Error")
		}
		return nil
	})
	return out, err
}

func jobView(row map[string]any, detail bool) (integrations.ImportJob, bool) {
	var out integrations.ImportJob
	id, state := text(row["id"]), text(row["status"])
	if id == nil {
		return out, false
	}
	out.ID = *id
	pending, valid := cancellationPending(row)
	if !valid {
		return out, false
	}
	out.CancellationPending = pending
	if state == nil || !integrations.JobStatus(*state) {
		if !detail {
			return out, false
		}
		out.Status = "failed"
	} else {
		out.Status = *state
	}
	if source := text(row["source_type"]); source != nil && (*source == "limitless" || *source == "transcript_files") {
		out.SourceType = source
	}
	out.CreatedAt, out.Error = text(row["created_at"]), text(row["error"])
	if row["created_at"] != nil && out.CreatedAt == nil || row["error"] != nil && out.Error == nil {
		return out, false
	}
	for name, dest := range map[string]**int64{"total_files": &out.TotalFiles, "processed_files": &out.ProcessedFiles,
		"conversations_created": &out.ConversationsCreated, "conversations_skipped": &out.ConversationsSkipped} {
		if row[name] != nil {
			*dest = integer(row[name])
			if *dest == nil {
				return out, false
			}
		}
	}
	return out, true
}

func cancellationPending(row map[string]any) (bool, bool) {
	value, ok := row["cancellation_pending"]
	if !ok {
		return false, true
	}
	return storedBool(value)
}
