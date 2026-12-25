package supportadminstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReportDates returns document dates newest first.
func (s *Store) ReportDates(ctx context.Context, call apix.Call, limit int) ([]string, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pinned.FeedbackReportDates(ctx, limit)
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
	row, found, err := s.pinned.ReadSupportRecord(ctx, "feedback_reports", date)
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
	row, found, err := s.pinned.ReadSupportRecord(ctx, "feedback_events", id)
	if err != nil {
		return "", err
	}
	if !found {
		return "", supportadmin.ErrNotFound
	}
	uid, ok := row["uid"].(string)
	if !ok || uid == "" {
		return "", supportadmin.ErrNotFound
	}
	return uid, nil
}
