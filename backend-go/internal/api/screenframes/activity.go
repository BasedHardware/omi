package screenframes

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	activityTimeLayout = "2006-01-02 15:04:05.000"
	summaryLimit       = 5000
)

// SyncRow is a device's screen observation and optional search vector.
type SyncRow struct {
	ID         *int64    `json:"id"`
	Timestamp  string    `json:"timestamp"`
	App        string    `json:"appName"`
	Title      string    `json:"windowTitle"`
	OCR        string    `json:"ocrText"`
	DeviceName string    `json:"deviceName"`
	DeviceID   string    `json:"clientDeviceId"`
	Embedding  []float64 `json:"embedding"`
	Eligible   bool      `json:"captureEligible"`
}

// UnmarshalJSON matches ScreenActivityRow's populate_by_name setting. An
// explicit alias takes precedence even when its value is false or empty.
func (row *SyncRow) UnmarshalJSON(data []byte) error {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(data, &fields); err != nil {
		return err
	}
	for _, field := range []struct {
		alias, name string
		target      any
	}{
		{"id", "", &row.ID}, {"timestamp", "", &row.Timestamp}, {"embedding", "", &row.Embedding},
		{"appName", "app_name", &row.App}, {"windowTitle", "window_title", &row.Title},
		{"ocrText", "ocr_text", &row.OCR}, {"deviceName", "device_name", &row.DeviceName},
		{"clientDeviceId", "client_device_id", &row.DeviceID}, {"captureEligible", "capture_eligible", &row.Eligible},
	} {
		value, ok := fields[field.alias]
		if !ok && field.name != "" {
			value, ok = fields[field.name]
		}
		if ok {
			if err := json.Unmarshal(value, field.target); err != nil {
				return err
			}
		}
	}
	return nil
}

type syncInput struct {
	Generation int64     `json:"account_generation"`
	Retention  *int64    `json:"deviceRetentionSeconds"`
	Rows       []SyncRow `json:"rows"`
}

func normalizeTimestamp(s string) (string, bool) {
	input := strings.Replace(strings.TrimSpace(s), " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if t, err := time.Parse(layout, input); err == nil {
			return t.UTC().Format(activityTimeLayout), true
		}
	}
	return "", false
}

func decodeSync(in apix.Input) (syncInput, *apix.Error) {
	req, err := decodeJSON[syncInput](in, false)
	if req.Rows == nil || err != nil {
		var fields map[string]json.RawMessage
		if json.Unmarshal(in.Body, &fields) == nil {
			if rows := fields["rows"]; len(rows) > 0 && rows[0] != '[' {
				return req, apix.Invalid(apix.Issue{Type: "list_type", Loc: []any{"body", "rows"}, Msg: "Input should be a valid list", Input: rows})
			}
		}
	}
	switch {
	case err != nil:
		return req, err
	case req.Rows == nil:
		return req, issue("body", "rows", "missing", "Field required")
	case req.Generation < 0:
		return req, issue("body", "account_generation", "greater_than_equal", "Input is below minimum")
	case req.Retention != nil && (*req.Retention < 1 || *req.Retention > MaxTTLSeconds):
		return req, issue("body", "deviceRetentionSeconds", "value_error", "Invalid retention")
	}
	for i, row := range req.Rows {
		stamp, ok := normalizeTimestamp(row.Timestamp)
		if !ok {
			return req, apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body", "rows", i, "timestamp"}, Msg: "Value error, screen activity timestamp must be ISO-8601 compatible", Input: row.Timestamp, Context: map[string]any{"error": map[string]any{}}})
		}
		if row.ID == nil {
			return req, issue("body", "rows", "value_error", "Invalid row identifier or timestamp")
		}
		req.Rows[i].Timestamp = stamp
	}
	return req, nil
}

func prepareActivity(req syncInput) (map[string]ActivityRow, []SyncRow, int64) {
	docs := make(map[string]ActivityRow, len(req.Rows))
	embedded := make([]SyncRow, 0)
	last := *req.Rows[0].ID
	for _, row := range req.Rows {
		id := strconv.FormatInt(*row.ID, 10)
		storage := id
		if row.DeviceID != "" {
			storage = row.DeviceID + "-" + id
		}
		storage = strings.TrimSpace(storage)
		if Opaque(storage) && len(storage) <= 1500 {
			docs[storage] = persistedActivity(row, id, storage, req)
		}
		last = max(last, *row.ID)
		if len(row.Embedding) != 0 {
			embedded = append(embedded, row)
		}
	}
	return docs, embedded, last
}

func persistedActivity(row SyncRow, id, storage string, req syncInput) ActivityRow {
	if *row.ID == 0 {
		id = storage
	}
	ocr := []rune(row.OCR)
	data := ActivityRow{
		"timestamp": row.Timestamp, "appName": row.App, "windowTitle": row.Title,
		"ocrText": string(ocr[:min(len(ocr), 1000)]), "localScreenshotId": id,
		"captureEligible": row.Eligible, "accountGeneration": req.Generation,
	}
	if row.DeviceName != "" {
		data["deviceName"] = row.DeviceName
	}
	if row.DeviceID != "" {
		data["clientDeviceId"] = row.DeviceID
	}
	if req.Retention != nil {
		data["deviceRetentionSeconds"] = *req.Retention
	}
	return data
}

type syncResult struct {
	Synced   int         `json:"synced"`
	Last     int64       `json:"last_id"`
	Requests *[]delivery `json:"frame_requests,omitempty"`
}

type delivery struct {
	ID           string  `json:"request_id"`
	DeviceID     string  `json:"device_id"`
	Generation   int64   `json:"account_generation"`
	Conversation *string `json:"conversation_id,omitempty"`
	Screenshot   *string `json:"screenshot_id,omitempty"`
	State        State   `json:"state"`
	Expires      string  `json:"expires_at"`
}

func (s service) sync(ctx context.Context, call apix.Call, req syncInput) (syncResult, error) {
	if len(req.Rows) == 0 {
		return syncResult{}, nil
	}
	if len(req.Rows) > 100 {
		return syncResult{}, refusal(400, apix.ReasonInvalidRequest, "Maximum 100 rows per batch")
	}
	rows, embedded, last := prepareActivity(req)
	if err := s.Activity.WriteActivity(ctx, call, rows); err != nil {
		return syncResult{}, refusal(500, reasonUnavailable, "Firestore write failed")
	}
	if len(embedded) != 0 {
		if s.SyncEffects == nil {
			return syncResult{}, vectorUnavailable()
		}
		if err := s.SyncEffects.WriteVectors(ctx, call, embedded); err != nil {
			return syncResult{}, vectorUnavailable()
		}
	}
	return syncResult{Synced: len(rows), Last: last, Requests: s.deliver(ctx, call, req)}, nil
}

func vectorUnavailable() *apix.Error {
	err := refusal(503, reasonUnavailable, "screen vector authorization is temporarily unavailable")
	err.Header = map[string]string{"Retry-After": "5"}
	return err
}

func (s service) deliver(ctx context.Context, call apix.Call, req syncInput) *[]delivery {
	id := req.Rows[0].DeviceID
	if id == "" || slices.ContainsFunc(req.Rows, func(row SyncRow) bool { return row.DeviceID != id }) {
		return nil
	}
	device := Device{ID: id, Generation: req.Generation}
	if s.SyncEffects != nil {
		if err := s.Promotions.Generation(ctx, call, req.Generation); err != nil {
			return nil
		}
		var retention int64
		if req.Retention != nil {
			retention = *req.Retention
		}
		if err := s.SyncEffects.ReconcileKeyframes(ctx, call, device, retention); err != nil {
			return nil
		}
	}
	rows, err := s.Requests.Pending(ctx, call, device, BatchLimit, true)
	if err != nil {
		return nil
	}
	result := make([]delivery, 0, len(rows))
	for _, row := range rows {
		result = append(result, delivery{
			ID: row.ID, DeviceID: row.DeviceID, Generation: row.Generation, Conversation: row.Conversation,
			Screenshot: row.Screenshot, State: row.State, Expires: pythonTime(row.Expires),
		})
	}
	return &result
}

func pythonTime(t time.Time) string {
	t = t.UTC().Truncate(time.Microsecond)
	if t.Nanosecond() != 0 {
		return t.Format("2006-01-02T15:04:05.000000-07:00")
	}
	return t.Format("2006-01-02T15:04:05-07:00")
}

var dayPattern = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)

func queryDay(in apix.Input) (ActivityQuery, *apix.Error) {
	if len(in.Query("date")) == 0 {
		return ActivityQuery{}, nil
	}
	date := query(in, "date")
	if !dayPattern.MatchString(date) {
		return ActivityQuery{}, apix.Invalid(apix.Issue{Type: "string_pattern_mismatch", Context: map[string]any{"pattern": dayPattern.String()}, Loc: []any{"query", "date"}, Input: date, Msg: "String should match pattern '" + dayPattern.String() + "'"})
	}
	if t, err := time.Parse(time.DateOnly, date); err != nil || t.Year() < 1 {
		return ActivityQuery{}, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Invalid date: expected a real YYYY-MM-DD date"}
	}
	return ActivityQuery{Start: date + " 00:00:00.000", End: date + " 23:59:59.999"}, nil
}

func decodeActivity(in apix.Input) (ActivityQuery, *apix.Error) {
	req, err := queryDay(in)
	if err != nil {
		return req, err
	}
	req.App = query(in, "app_filter")
	if !textLength(req.App, 0, 500) {
		return req, apix.Invalid(apix.Issue{Type: "string_too_long", Loc: []any{"query", "app_filter"}, Input: req.App, Context: map[string]any{"max_length": 500}, Msg: "String should have at most 500 characters"})
	}
	limit, err := queryInt(in, "limit", 500, 1, summaryLimit)
	req.Limit = int(limit)
	return req, err
}

func decodeSummary(in apix.Input) (ActivityQuery, *apix.Error) {
	req, err := queryDay(in)
	req.Summary = true
	req.Limit = summaryLimit + 1
	return req, err
}

func (s service) activity(ctx context.Context, call apix.Call, req ActivityQuery) ([]ActivityRow, error) {
	rows, err := s.Activity.ListActivity(ctx, call, req)
	if err != nil {
		return nil, unavailable(err)
	}
	return rows, nil
}

func (s service) summary(ctx context.Context, call apix.Call, req ActivityQuery) (summaryResult, error) {
	rows, err := s.activity(ctx, call, req)
	if err != nil {
		return summaryResult{}, err
	}
	return summarize(rows), nil
}

func unavailable(err error) error {
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	return refusal(503, reasonUnavailable, "Screen frames unavailable")
}
