package supportadminstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ReportDates returns document dates newest first.
func (s *Store) ReportDates(ctx context.Context, call apix.Call, limit int) ([]string, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pinned.ScanGlobal(ctx, docstore.GroupScan{
		Collection: "feedback_reports", Fields: []string{"date"},
		Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true, Limit: limit,
	})
	if err != nil {
		return nil, err
	}
	dates := make([]string, 0, len(rows))
	for _, row := range rows {
		if date, ok := strings.CutPrefix(row.Path, "feedback_reports/"); ok {
			dates = append(dates, date)
		}
	}
	return dates, nil
}

// Report reads the single report from the pinned store.
func (s *Store) Report(ctx context.Context, call apix.Call, date string) (map[string]any, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	row, found, err := readRoot(ctx, s.pinned, "feedback_reports", date)
	if err == nil && !found {
		err = supportadmin.ErrNotFound
	}
	return row, err
}

// EventOwner decodes only uid from the stored feedback event.
func (s *Store) EventOwner(ctx context.Context, call apix.Call, id string) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	ref, err := docstore.Doc("feedback_events", id)
	if err != nil {
		return "", err
	}
	var row struct {
		UID string `firestore:"uid"`
	}
	found, err := s.pinned.ReadGlobal(ctx, ref, &row)
	if err != nil {
		return "", err
	}
	if !found {
		return "", supportadmin.ErrNotFound
	}
	return row.UID, nil
}
